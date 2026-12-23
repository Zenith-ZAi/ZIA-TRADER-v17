#!/usr/bin/env python3
"""B5.5 — evidência real de execução na Binance Spot Testnet.

Todos os pedidos passam por OrderManager -> RiskAI -> ExecutionEngine ->
BinanceSpotAdapter. Nenhuma ordem é enviada à Mainnet. Credenciais vêm do
ambiente (`~/.zia/b4.env`) e nunca são impressas.

Uso:
    set -a; . ~/.zia/b4.env; set +a
    PYTHONPATH=.:tests python scripts/homologation/b5_testnet_evidence.py
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("BINANCE_MODE", "testnet")
os.environ.setdefault("BINANCE_BASE_URL", "https://testnet.binance.vision/api")
os.environ.setdefault("BINANCE_API_KEY", os.getenv("BINANCE_TESTNET_KEY", ""))
os.environ.setdefault("BINANCE_SECRET_KEY", os.getenv("BINANCE_TESTNET_SECRET", ""))
os.environ.setdefault("ORDER_MANAGER_MODE", "auto")
os.environ.setdefault("ORDER_CONFIRMATION_REQUIRED", "false")
os.environ.setdefault("AUTONOMOUS_TRADING_ENABLED", "true")
os.environ.setdefault("MANUAL_TRADING_ENABLED", "false")
os.environ.setdefault("SHADOW_MODE_ENABLED", "true")
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")
os.environ.setdefault("LIVE_KILL_SWITCH", "true")
os.environ.setdefault("MAX_RISK_PER_TRADE", "0.0002")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/15")
os.environ.setdefault("REDIS_REQUIRED_FOR_AUTONOMOUS", "true")
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/zia_b5_testnet_evidence.db")

from config.settings import Settings  # noqa: E402
from database_manager import DatabaseManager  # noqa: E402
from execution.execution_engine import ExecutionEngine  # noqa: E402
from execution.market_connector import MarketConnector  # noqa: E402
from execution.order_manager import OrderManager  # noqa: E402
from infra.redis_cache import RedisCache  # noqa: E402

SYMBOL = "BTC/USDT"
ACCOUNT = "b5-testnet-evidence"
DB_PATH = Path("/tmp/zia_b5_testnet_evidence.db")


def redact(value):
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items() if "key" not in key.lower() and "secret" not in key.lower()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


async def main() -> int:
    DB_PATH.unlink(missing_ok=True)
    steps: dict[str, dict] = {}
    settings = Settings()
    if str(settings.BINANCE_MODE).lower() != "testnet":
        raise SystemExit("BINANCE_MODE precisa ser testnet")
    if "testnet.binance.vision" not in str(settings.BINANCE_BASE_URL):
        raise SystemExit("BINANCE_BASE_URL precisa apontar para a Testnet")

    db = DatabaseManager(f"sqlite:///{DB_PATH}", equity_ledger_capture_enabled=True)
    db.create_tables()
    db.create_or_update_account_state(ACCOUNT, 10000.0, 10000.0)
    db.append_equity_ledger_event(
        account_id=ACCOUNT,
        source="binance_testnet",
        source_event_id=f"b5-equity-{uuid.uuid4().hex[:16]}",
        line_no=0,
        event_type="balance_snapshot",
        asset="USDT",
        amount="10000",
        occurred_at=datetime.now(timezone.utc),
        balance_component="equity",
    )
    redis = RedisCache(settings.REDIS_URL)
    market = MarketConnector(settings)
    engine = ExecutionEngine(settings, market, redis, db_manager=db, account_id=ACCOUNT)
    manager = OrderManager(settings, market, engine)
    started = time.perf_counter()
    try:
        await market.connect()
        adapter = market._adapter._adapter
        steps["connectivity"] = {
            "status": "PASSED",
            "base_url": settings.BINANCE_BASE_URL,
            "tls": "httpx verified",
            "server_time_offset_ms": int(getattr(adapter, "server_time_offset_ms", 0)),
            "redis_persistent": redis.is_persistent,
        }

        filters = await adapter._ensure_filters("BTCUSDT")
        steps["filters"] = {
            "status": "PASSED",
            "LOT_SIZE": filters.get("LOT_SIZE"),
            "PRICE_FILTER": filters.get("PRICE_FILTER"),
            "MIN_NOTIONAL": filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL"),
        }

        balances = await market.get_account_balance()
        steps["balances"] = {
            "status": "PASSED" if balances else "FAILED",
            "USDT": float(balances.get("USDT", 0.0)),
            "BTC": float(balances.get("BTC", 0.0)),
        }
        ticker = await market.get_market_data(SYMBOL)
        last = float(ticker["last"])
        steps["quote"] = {"status": "PASSED", "last": last, "source": ticker.get("timestamp_source")}

        client_id = f"b5-buy-{uuid.uuid4().hex[:18]}"
        buy = await manager.submit(
            {
                "symbol": SYMBOL,
                "action": "buy",
                "order_type": "market",
                "price": last,
                "quantity": 0.001,
                "confidence": 1.0,
                "signal_validated": True,
                "client_order_id": client_id,
            },
            source="ai",
            confirmed=True,
            market_context={"trend_alignment": {"passed": True}},
        )
        buy_exec = buy.get("execution", buy)
        steps["market_buy"] = {
            "status": "PASSED" if buy.get("status") == "success" else "FAILED",
            "order_id": buy_exec.get("order_id"),
            "client_order_id": client_id,
            "filled_quantity": buy_exec.get("filled_quantity"),
            "filled_price": buy_exec.get("filled_price"),
            "commission": buy_exec.get("commission"),
            "reason": buy.get("reason"),
        }
        if buy.get("status") != "success":
            raise RuntimeError(f"compra falhou: {buy}")

        order_id = str(buy_exec["order_id"])
        exchange_order = await market.get_order_status(order_id)
        steps["order_ack"] = {
            "status": "PASSED" if str(exchange_order.get("status")).upper() == "FILLED" else "FAILED",
            "exchange_status": exchange_order.get("status"),
            "order_id": order_id,
        }

        ledger_after_buy = db.get_open_position_ledger(ACCOUNT)
        steps["position_ledger"] = {
            "status": "PASSED" if ledger_after_buy else "FAILED",
            "positions": [
                {
                    "symbol": row.symbol,
                    "quantity": row.quantity,
                    "average_entry_price": row.average_entry_price,
                    "fees_paid": row.fees_paid,
                    "status": row.status,
                }
                for row in ledger_after_buy
            ],
        }

        base_balance = float((await market.get_account_balance()).get("BTC", 0.0))
        exit_quantity = min(float(ledger_after_buy[0].quantity), base_balance)
        exit_quantity = float((await adapter.normalize_order_values("BTCUSDT", exit_quantity))["quantity"])
        sell = await manager.submit_exit(
            {"symbol": SYMBOL, "quantity": exit_quantity, "price": last, "exit_reason": "b5_homologation"},
            source="ai",
            market_context={"exchange_balances": await market.get_account_balance()},
        )
        sell_exec = sell.get("execution", sell)
        steps["market_sell"] = {
            "status": "PASSED" if sell.get("status") == "success" else "FAILED",
            "order_id": sell_exec.get("order_id"),
            "quantity": exit_quantity,
            "filled_price": sell_exec.get("filled_price"),
            "commission": sell_exec.get("commission"),
            "reason": sell.get("reason"),
        }

        closed = db.get_open_position_ledger(ACCOUNT)
        fills = db.get_position_fills(int(ledger_after_buy[0].id))
        steps["realized_pnl"] = {
            "status": "PASSED" if not closed else "FAILED",
            "remaining_positions": len(closed),
            "fills": len(fills),
            "realized_pnl": sum(float(fill.realized_pnl) for fill in fills),
            "fees": sum(float(fill.fee) for fill in fills),
        }

        limit_price = round(last * 0.5, 2)
        limit = await manager.submit(
            {
                "symbol": SYMBOL,
                "action": "buy",
                "order_type": "limit",
                "price": limit_price,
                "quantity": 0.001,
                "confidence": 1.0,
                "signal_validated": True,
            },
            source="ai",
            confirmed=True,
            market_context={"trend_alignment": {"passed": True}},
        )
        limit_exec = limit.get("execution", limit)
        limit_id = str(limit_exec.get("order_id") or "")
        steps["limit_order"] = {
            "status": "PASSED" if limit_exec.get("status") in {"open", "pending"} and limit_id else "FAILED",
            "order_id": limit_id,
            "exchange_status": limit_exec.get("status"),
            "price": limit_price,
        }
        if limit_id:
            cancelled = await manager.cancel(limit_id, symbol=SYMBOL)
            cancelled_status = (cancelled.get("exchange") or {}).get("exchange_status")
            steps["cancel"] = {
                "status": "PASSED" if cancelled.get("status") == "cancelled" and cancelled_status in {"CANCELED", "CANCELLED"} else "FAILED",
                "order_id": limit_id,
                "exchange_status": cancelled_status,
            }

        reconciliation = await engine.reconciler.reconcile()
        steps["reconciliation"] = {
            "status": "PASSED" if reconciliation.get("status") == "ok" else "FAILED",
            "detail": reconciliation,
        }
    except Exception as exc:  # noqa: BLE001 - evidência deve registrar falha real
        steps.setdefault("fatal", {})["status"] = "FAILED"
        steps["fatal"]["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            await market.close()
        except Exception:
            pass

    result = {
        "phase": "B5.5",
        "environment": "binance_spot_testnet",
        "mainnet_used": False,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "steps": redact(steps),
        "result": "PASSED" if steps and all(step.get("status") == "PASSED" for step in steps.values()) else "FAILED",
    }
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["result"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

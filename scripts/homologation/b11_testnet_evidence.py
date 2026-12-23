#!/usr/bin/env python3
"""B11 — evidência real controlada na Binance Spot Testnet.

O caminho exercitado é o código atual: OrderManager -> TradingGateEvaluator
G1-G12 -> RiskAI -> ExecutionEngine -> adapter Binance Testnet -> ledger ->
reconciliação. As ordens são manuais e explícitas porque não existe modelo real
`production_eligible`; a autonomia permanece bloqueada por G4/G5. Nenhuma ordem
é enviada à Mainnet. Segredos são lidos do ambiente e nunca impressos.

Uso:
    set -a; . ~/.zia/b4.env; set +a
    PYTHONPATH=.:tests .venv/bin/python scripts/homologation/b11_testnet_evidence.py
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("BINANCE_MODE", "testnet")
os.environ.setdefault("BINANCE_BASE_URL", "https://testnet.binance.vision/api")
os.environ.setdefault("BINANCE_API_KEY", os.getenv("BINANCE_TESTNET_KEY", ""))
os.environ.setdefault("BINANCE_SECRET_KEY", os.getenv("BINANCE_TESTNET_SECRET", ""))
os.environ.setdefault("ORDER_MANAGER_MODE", "manual")
os.environ.setdefault("ORDER_CONFIRMATION_REQUIRED", "false")
os.environ.setdefault("MANUAL_TRADING_ENABLED", "true")
os.environ.setdefault("AUTONOMOUS_TRADING_ENABLED", "false")
os.environ.setdefault("SHADOW_MODE_ENABLED", "true")
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")
os.environ.setdefault("LIVE_MODE", "false")
os.environ.setdefault("LIVE_KILL_SWITCH", "true")
os.environ.setdefault("MAX_RISK_PER_TRADE", "0.0002")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/14")
os.environ.setdefault("REDIS_REQUIRED_FOR_AUTONOMOUS", "true")
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/zia_b11_testnet_evidence.db")

from config.settings import Settings  # noqa: E402
from database_manager import DatabaseManager  # noqa: E402
from execution.execution_engine import ExecutionEngine  # noqa: E402
from execution.market_connector import MarketConnector  # noqa: E402
from execution.order_manager import OrderManager  # noqa: E402
from infra.redis_cache import RedisCache  # noqa: E402

SYMBOL = "BTC/USDT"
ACCOUNT = "b11-testnet-evidence"
DB_PATH = Path("/tmp/zia_b11_testnet_evidence.db")
OUTPUT = Path("docs/evidence/b11_testnet_evidence.json")


def redact(value):
    if isinstance(value, dict):
        return {
            key: redact(item)
            for key, item in value.items()
            if "key" not in key.lower() and "secret" not in key.lower()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def status_of(payload: dict) -> str:
    return "PASSED" if payload.get("status") in {"success", "pending", "open"} else "FAILED"


async def main() -> int:
    DB_PATH.unlink(missing_ok=True)
    started = time.perf_counter()
    steps: dict[str, dict] = {}
    settings = Settings()
    if str(settings.BINANCE_MODE).lower() != "testnet":
        raise SystemExit("BINANCE_MODE precisa ser testnet")
    if "testnet.binance.vision" not in str(settings.BINANCE_BASE_URL):
        raise SystemExit("BINANCE_BASE_URL precisa apontar para a Testnet")
    if settings.LIVE_TRADING_ENABLED or settings.LIVE_MODE:
        raise SystemExit("flags live devem permanecer false")

    db = DatabaseManager(f"sqlite:///{DB_PATH}", equity_ledger_capture_enabled=True)
    db.create_tables()
    db.create_or_update_account_state(ACCOUNT, 10000.0, 10000.0)
    db.append_equity_ledger_event(
        account_id=ACCOUNT,
        source="binance_testnet",
        source_event_id=f"b11-equity-{uuid.uuid4().hex[:16]}",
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

    try:
        await market.connect()
        adapter = market._adapter._adapter
        steps["connectivity"] = {
            "status": "PASSED",
            "environment": "binance_spot_testnet",
            "base_url": settings.BINANCE_BASE_URL,
            "tls": "httpx verified",
            "server_time_offset_ms": int(getattr(adapter, "server_time_offset_ms", 0)),
            "redis_persistent": redis.is_persistent,
            "manual_mode": manager.mode,
        }

        # Execuções anteriores podem deixar stops/alvos órfãos. A limpeza é
        # restrita ao BTCUSDT da Testnet e ocorre antes de qualquer nova ordem.
        stale_orders = [
            item for item in (await adapter.get_open_orders() or [])
            if str(item.get("symbol") or "").upper() == "BTCUSDT"
        ]
        cleanup_errors = []
        for item in stale_orders:
            try:
                await adapter.cancel_order(str(item.get("order_id")))
            except Exception as exc:  # noqa: BLE001
                cleanup_errors.append({"order_id": item.get("order_id"), "error": str(exc)})
        steps["stale_open_orders_cleanup"] = {
            "status": "PASSED" if not cleanup_errors else "FAILED",
            "cancelled": len(stale_orders) - len(cleanup_errors),
            "errors": cleanup_errors,
        }

        filters = await adapter._ensure_filters("BTCUSDT")
        steps["filters"] = {
            "status": "PASSED",
            "LOT_SIZE": filters.get("LOT_SIZE"),
            "PRICE_FILTER": filters.get("PRICE_FILTER"),
            "MIN_NOTIONAL": filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL"),
        }

        balances = await market.get_account_balance()
        steps["balances_before"] = {
            "status": "PASSED" if balances else "FAILED",
            "USDT": float(balances.get("USDT", 0.0)),
            "BTC": float(balances.get("BTC", 0.0)),
        }
        ticker = await market.get_market_data(SYMBOL)
        last = float(ticker["last"])
        steps["quote"] = {
            "status": "PASSED" if last > 0 else "FAILED",
            "last": last,
            "source": ticker.get("timestamp_source"),
        }

        buy_client_id = f"b11-buy-{uuid.uuid4().hex[:18]}"
        buy = await manager.submit(
            {
                "symbol": SYMBOL,
                "action": "buy",
                "order_type": "market",
                "price": last,
                "quantity": 0.001,
                "confidence": 1.0,
                "client_order_id": buy_client_id,
            },
            source="manual",
            confirmed=True,
        )
        buy_exec = buy.get("execution", buy)
        steps["market_buy"] = {
            "status": status_of(buy),
            "order_id": buy_exec.get("order_id"),
            "client_order_id": buy_client_id,
            "filled_quantity": buy_exec.get("filled_quantity"),
            "filled_price": buy_exec.get("filled_price"),
            "commission": buy_exec.get("commission"),
            "failed_gate": buy.get("failed_gate"),
            "reason": buy.get("reason"),
        }
        steps["protection_orders"] = {
            "status": "PASSED"
            if (buy_exec.get("protection") or {}).get("status") == "success"
            else "FAILED",
            "detail": buy_exec.get("protection"),
        }
        if buy.get("status") != "success":
            raise RuntimeError(f"compra manual falhou: {buy.get('reason') or buy.get('status')}")

        order_id = str(buy_exec["order_id"])
        ack_one = await market.get_order_status(order_id)
        ack_two = await market.get_order_status(order_id)
        steps["order_ack_and_idempotent_read"] = {
            "status": "PASSED"
            if str(ack_one.get("status")).upper() == "FILLED"
            and str(ack_two.get("status")).upper() == "FILLED"
            else "FAILED",
            "order_id": order_id,
            "exchange_status_first": ack_one.get("status"),
            "exchange_status_second": ack_two.get("status"),
            "same_order_id": str(ack_one.get("order_id")) == str(ack_two.get("order_id")),
        }

        ledger_after_buy = db.get_open_position_ledger(ACCOUNT)
        steps["position_ledger_after_buy"] = {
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
            {
                "symbol": SYMBOL,
                "quantity": exit_quantity,
                "price": last,
                "exit_reason": "b11_homologation",
            },
            source="manual",
            market_context={"exchange_balances": await market.get_account_balance()},
        )
        sell_exec = sell.get("execution", sell)
        steps["market_sell"] = {
            "status": status_of(sell),
            "order_id": sell_exec.get("order_id"),
            "quantity": exit_quantity,
            "filled_price": sell_exec.get("filled_price"),
            "commission": sell_exec.get("commission"),
            "failed_gate": sell.get("failed_gate"),
            "reason": sell.get("reason"),
        }

        open_after_sell = [
            item for item in (await adapter.get_open_orders() or [])
            if str(item.get("symbol") or "").upper() == "BTCUSDT"
        ]
        protection_cancel = sell_exec.get("protection_cancel") or {}
        steps["protection_cancellation"] = {
            "status": "PASSED"
            if sell.get("status") == "success"
            and protection_cancel.get("status") == "success"
            and not open_after_sell
            else "FAILED",
            "detail": protection_cancel,
            "open_orders_after_exit": len(open_after_sell),
        }

        closed = db.get_open_position_ledger(ACCOUNT)
        fills = db.get_position_fills(int(ledger_after_buy[0].id))
        steps["realized_pnl"] = {
            "status": "PASSED" if not closed and sell.get("status") == "success" else "FAILED",
            "remaining_positions": len(closed),
            "fills": len(fills),
            "realized_pnl": sum(float(fill.realized_pnl) for fill in fills),
            "fees": sum(float(fill.fee) for fill in fills),
        }

        # Dentro da banda PERCENT_PRICE_BY_SIDE, mas abaixo do mercado para não
        # preencher imediatamente.
        limit_price = round(last * 0.99, 2)
        limit_client_id = f"b11-limit-{uuid.uuid4().hex[:18]}"
        limit = await manager.submit(
            {
                "symbol": SYMBOL,
                "action": "buy",
                "order_type": "limit",
                "price": limit_price,
                "quantity": 0.001,
                "confidence": 1.0,
                "client_order_id": limit_client_id,
            },
            source="manual",
            confirmed=True,
        )
        limit_exec = limit.get("execution", limit)
        limit_id = str(limit_exec.get("order_id") or "")
        steps["limit_order"] = {
            "status": "PASSED"
            if limit_exec.get("status") in {"open", "pending"} and limit_id
            else "FAILED",
            "order_id": limit_id,
            "client_order_id": limit_client_id,
            "exchange_status": limit_exec.get("status"),
            "price": limit_price,
        }

        duplicate = await manager.submit(
            {
                "symbol": SYMBOL,
                "action": "buy",
                "order_type": "limit",
                "price": limit_price,
                "quantity": 0.001,
                "confidence": 1.0,
                "client_order_id": limit_client_id,
            },
            source="manual",
            confirmed=True,
        )
        duplicate_exec = duplicate.get("execution", duplicate)
        open_duplicates = [
            item for item in (await adapter.get_open_orders() or [])
            if str(item.get("client_order_id") or "") == limit_client_id
        ]
        steps["duplicate_submission"] = {
            "status": "PASSED"
            if len(open_duplicates) == 1
            and (
                str(duplicate_exec.get("order_id") or "") == limit_id
                or duplicate_exec.get("status") in {"rejected", "error"}
            )
            else "FAILED",
            "first_order_id": limit_id,
            "duplicate_order_id": duplicate_exec.get("order_id"),
            "duplicate_status": duplicate_exec.get("status"),
            "reason": duplicate.get("reason"),
            "failed_gate": duplicate.get("failed_gate"),
            "open_orders_with_client_id": len(open_duplicates),
        }

        if limit_id:
            cancelled = await manager.cancel(limit_id, symbol=SYMBOL)
            cancelled_status = (cancelled.get("exchange") or {}).get("exchange_status")
            steps["cancel"] = {
                "status": "PASSED"
                if cancelled.get("status") == "cancelled"
                and cancelled_status in {"CANCELED", "CANCELLED"}
                else "FAILED",
                "order_id": limit_id,
                "exchange_status": cancelled_status,
            }

        # Rejeição determinística: preço muito fora da banda
        # PERCENT_PRICE_BY_SIDE. A chamada crua evita que o normalizador
        # local "corrija" o preço antes de a exchange rejeitá-lo.
        rejection_error = None
        try:
            await adapter._request(
                "POST",
                "/v3/order",
                {
                    "symbol": adapter.symbol_code(SYMBOL),
                    "side": "BUY",
                    "type": "LIMIT",
                    "timeInForce": "GTC",
                    "quantity": "0.001",
                    "price": "0.01",
                    "newClientOrderId": f"b11-reject-{uuid.uuid4().hex[:18]}",
                },
                signed=True,
            )
        except Exception as exc:  # noqa: BLE001 - rejeição da exchange é esperada
            rejection_error = f"{type(exc).__name__}: {exc}"
        steps["exchange_rejection"] = {
            "status": "PASSED" if rejection_error else "FAILED",
            "reason": (rejection_error or "exchange aceitou preço fora da banda")[:500],
        }

        try:
            rejected = await manager.submit(
                {
                    "symbol": SYMBOL,
                    "action": "buy",
                    "order_type": "market",
                    "price": last,
                    "quantity": 0,
                },
                source="manual",
                confirmed=True,
            )
        except Exception as exc:  # rejeição local esperada antes da exchange
            rejected = {"status": "rejected", "reason": f"{type(exc).__name__}: {exc}"}
        steps["local_rejection"] = {
            "status": "PASSED" if rejected.get("status") in {"rejected", "error"} else "FAILED",
            "reason": rejected.get("reason"),
            "failed_gate": rejected.get("failed_gate"),
            "no_order_id": not bool(rejected.get("order_id")),
        }

        reconciliation = await engine.reconciler.reconcile()
        steps["reconciliation"] = {
            "status": "PASSED" if reconciliation.get("status") == "ok" else "FAILED",
            "detail": {
                "status": reconciliation.get("status"),
                "open_orders_count": reconciliation.get("open_orders_count"),
                "positions_count": reconciliation.get("positions_count"),
                "remote_orders": reconciliation.get("remote_orders"),
                "protection_client_order_ids": reconciliation.get("protection_client_order_ids"),
                "untracked_remote_client_order_ids": reconciliation.get("untracked_remote_client_order_ids"),
                "local_intents_without_remote_order": reconciliation.get("local_intents_without_remote_order"),
                "unresolved_order_intents": reconciliation.get("unresolved_order_intents"),
                "local_positions": reconciliation.get("local_positions"),
            },
        }
    except Exception as exc:  # noqa: BLE001 - evidência registra falha real
        steps.setdefault("fatal", {})["status"] = "FAILED"
        steps["fatal"]["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            await market.close()
        except Exception:
            pass

    result = {
        "phase": "B11",
        "environment": "binance_spot_testnet",
        "mainnet_used": False,
        "live_flags": {
            "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
            "live_mode": settings.LIVE_MODE,
            "kill_switch": settings.LIVE_KILL_SWITCH,
            "shadow": settings.SHADOW_MODE_ENABLED,
        },
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "steps": redact(steps),
        "result": "PASSED"
        if steps and all(step.get("status") == "PASSED" for step in steps.values())
        else "FAILED",
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["result"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

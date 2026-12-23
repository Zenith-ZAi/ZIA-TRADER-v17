"""Bounded B7 functional validation for the Sandbox.

This script is intentionally not a soak, stress, or production test. It starts
the real FastAPI lifespan with a temporary SQLite database, the simulated
exchange adapter, and test-only manual-trading settings. It never selects the
Mainnet adapter, never reads external credentials, and never sends a real order.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import secrets
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.application import create_app  # noqa: E402
from config.settings import Settings  # noqa: E402
from core.model_voting import aggregate_model_votes  # noqa: E402


def _version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _memory_gib() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 1024 / 1024, 2)
    except (OSError, ValueError):
        return None
    return None


def environment_snapshot() -> dict[str, Any]:
    usage = shutil.disk_usage(REPO_ROOT)
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "memory_total_gib": _memory_gib(),
        "disk_free_gib": round(usage.free / 1024**3, 2),
        "gpu_device_present": Path("/dev/nvidia0").exists(),
        "packages": {
            name: _version(name)
            for name in ("fastapi", "pydantic", "sqlalchemy", "redis", "torch", "pandas")
        },
    }


def _check(
    checks: list[dict[str, Any]],
    name: str,
    passed: bool,
    *,
    detail: Any = None,
    required: bool = True,
    latency_ms: float | None = None,
) -> None:
    item: dict[str, Any] = {
        "name": name,
        "status": "PASSED" if passed else ("FAILED" if required else "SKIPPED"),
        "required": required,
        "detail": detail,
    }
    if latency_ms is not None:
        item["latency_ms"] = round(latency_ms, 2)
    checks.append(item)


def _timed_call(fn, *args, **kwargs) -> tuple[Any, float]:
    started = time.perf_counter()
    result = fn(*args, **kwargs)
    return result, (time.perf_counter() - started) * 1000


def _settings(database_url: str, password: str, secret: str) -> Settings:
    return Settings(
        PROJECT_NAME="B7 functional validation",
        VERSION="1.1.0-b7",
        ENVIRONMENT="development",
        AUTO_START_ENGINES=False,
        DATABASE_URL=database_url,
        BINANCE_MODE="simulated",
        MARKET_ADAPTER="binance",
        AUTH_MODE="env",
        AUTH_USERNAME="b7-runtime",
        AUTH_PASSWORD=password,
        DEMO_AUTH_ENABLED=False,
        SECRET_KEY=secret,
        ACCESS_TOKEN_EXPIRE_MINUTES=15,
        MANUAL_TRADING_ENABLED=True,
        ORDER_MANAGER_MODE="manual",
        ORDER_CONFIRMATION_REQUIRED=True,
        AUTONOMOUS_TRADING_ENABLED=False,
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        LIVE_KILL_SWITCH=True,
        SHADOW_MODE_ENABLED=True,
        NEURAL_MODELS_ENABLED=False,
        EQUITY_LEDGER_CAPTURE_ENABLED=True,
        MARKET_DATA_INGESTION_ENABLED=True,
        MARKET_DATA_BINANCE_PUBLIC_ENABLED=True,
        SIMULATED_DATA_SEED=42,
    )


def _start(settings: Settings) -> tuple[TestClient, Any]:
    app = create_app(settings)
    client = TestClient(app)
    client.__enter__()
    return client, app


def _stop(client: TestClient) -> None:
    client.__exit__(None, None, None)


def _login(client: TestClient, password: str) -> dict[str, str]:
    response = client.post(
        "/token",
        data={"username": "b7-runtime", "password": password},
    )
    response.raise_for_status()
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _seed_verified_ledger(db_manager: Any) -> dict[str, Any]:
    db_manager.create_or_update_account_state("default_account", 10000.0, 10000.0)
    inserted = db_manager.append_equity_ledger_event(
        account_id="default_account",
        source="b7_smoke",
        source_event_id=f"b7-snapshot-{secrets.token_hex(4)}",
        line_no=1,
        event_type="balance_snapshot",
        asset="USDT",
        amount="10000",
        occurred_at=datetime.now(timezone.utc),
        balance_component="equity",
    )
    snapshot = db_manager.get_verified_risk_periods("default_account", datetime.now(timezone.utc))
    return {
        "ledger_event": {key: inserted.get(key) for key in ("status", "id", "canonical_sha256")},
        "verified_snapshot": snapshot,
    }


def run_validation(output_path: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    evidence: dict[str, Any] = {
        "phase": "B7",
        "mode": "bounded_functional_validation",
        "production": False,
        "mainnet": False,
        "soak": False,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "environment": environment_snapshot(),
        "settings": {},
        "checks": checks,
        "lifecycle": {},
        "limitations": [
            "SQLite temporário; PostgreSQL/Redis reais não são exercitados pelo harness.",
            "Exchange simulada; nenhuma ordem financeira real é enviada.",
            "NEURAL_MODELS_ENABLED=false; inferência neural real não é declarada validada.",
            "Sem soak, stress, concorrência em larga escala ou treino longo.",
        ],
    }

    password = secrets.token_urlsafe(24)
    secret = secrets.token_urlsafe(48)
    run_dir = Path(tempfile.mkdtemp(prefix="zia-b7-"))
    database_path = run_dir / "b7_functional.sqlite3"
    database_url = f"sqlite:///{database_path}"

    settings = _settings(database_url, password, secret)
    evidence["settings"] = {
        "database": "sqlite_temporary",
        "exchange_mode": settings.BINANCE_MODE,
        "manual_trading_enabled": settings.MANUAL_TRADING_ENABLED,
        "order_manager_mode": settings.ORDER_MANAGER_MODE,
        "order_confirmation_required": settings.ORDER_CONFIRMATION_REQUIRED,
        "autonomous_trading_enabled": settings.AUTONOMOUS_TRADING_ENABLED,
        "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
        "live_kill_switch": settings.LIVE_KILL_SWITCH,
        "shadow_mode_enabled": settings.SHADOW_MODE_ENABLED,
        "neural_models_enabled": settings.NEURAL_MODELS_ENABLED,
        "ensemble_weights": dict(settings.ENSEMBLE_WEIGHTS),
    }

    client = None
    app = None
    try:
        started = time.perf_counter()
        client, app = _start(settings)
        startup_ms = (time.perf_counter() - started) * 1000
        runtime = app.state.runtime
        manager = runtime.trading_manager
        db_manager = runtime.db_manager
        _check(checks, "core_runtime_started", runtime is not None, detail=type(runtime).__name__, latency_ms=startup_ms)
        _check(
            checks,
            "simulated_exchange_connected",
            bool(manager.exchange_connector.is_connected),
            detail={"mode": settings.BINANCE_MODE},
        )
        _check(
            checks,
            "redis_health",
            bool(
                manager.redis_cache.health().get("persistent")
                or manager.redis_cache.health().get("ok")
            ),
            detail=manager.redis_cache.health(),
        )

        ui, ui_ms = _timed_call(client.get, "/ui")
        _check(
            checks,
            "frontend_index_served",
            ui.status_code == 200 and "login-form" in ui.text and "/ui/app.js" in ui.text,
            detail={"status_code": ui.status_code, "content_type": ui.headers.get("content-type")},
            latency_ms=ui_ms,
        )
        asset, asset_ms = _timed_call(client.get, "/ui/app.js")
        _check(
            checks,
            "frontend_asset_served",
            asset.status_code == 200 and "/order/confirm" in asset.text and "localStorage." not in asset.text,
            detail={"status_code": asset.status_code},
            latency_ms=asset_ms,
        )

        unauthorized, unauthorized_ms = _timed_call(client.get, "/status")
        _check(
            checks,
            "status_requires_authentication",
            unauthorized.status_code == 401,
            detail={"status_code": unauthorized.status_code},
            latency_ms=unauthorized_ms,
        )
        headers = _login(client, password)
        _check(checks, "frontend_login_contract", bool(headers["Authorization"].startswith("Bearer ")))

        seeded = _seed_verified_ledger(db_manager)
        _check(
            checks,
            "verified_equity_ledger_seeded",
            seeded["verified_snapshot"] is not None
            and seeded["verified_snapshot"].get("complete") is True,
            detail=seeded,
        )

        health, health_ms = _timed_call(client.get, "/healthz")
        _check(
            checks,
            "health_endpoint",
            health.status_code == 200 and health.json().get("status") in {"ok", "degraded"},
            detail={"status_code": health.status_code, "body": health.json()},
            latency_ms=health_ms,
        )

        status, status_ms = _timed_call(client.get, "/status", headers=headers)
        status_body = status.json()
        _check(
            checks,
            "status_endpoint",
            status.status_code == 200 and status_body.get("exchange", {}).get("connected") is True,
            detail={"status_code": status.status_code, "balance": status_body.get("balance")},
            latency_ms=status_ms,
        )

        market, market_ms = _timed_call(client.get, "/market?symbol=BTC/USDT", headers=headers)
        market_body = market.json()
        _check(
            checks,
            "real_market_contract",
            market.status_code == 200
            and market_body.get("symbol") == "BTCUSDT"
            and float(market_body.get("market", {}).get("last", 0)) > 0,
            detail={"status_code": market.status_code, "source": market_body.get("market", {}).get("timestamp_source")},
            latency_ms=market_ms,
        )

        collection, collection_ms = _timed_call(
            client.post,
            "/market-data/collect",
            headers=headers,
            json={
                "asset_class": "crypto",
                "symbols": ["BTCUSDT"],
                "providers": ["binance_public"],
                "timeframe": "1h",
                "limit": 20,
                "dry_run": False,
            },
        )
        collection_body = collection.json() if collection.headers.get("content-type", "").startswith("application/json") else {}
        provider_results = collection_body.get("provider_results", [])
        persisted_rows = sum(int(item.get("persisted_rows", 0)) for item in provider_results)
        with db_manager.engine.connect() as connection:
            stored_rows = int(connection.exec_driver_sql("SELECT COUNT(*) FROM market_candles").scalar() or 0)
        _check(
            checks,
            "public_real_feed_ingested",
            collection.status_code == 200
            and collection_body.get("status") == "completed"
            and persisted_rows > 0
            and stored_rows >= persisted_rows,
            detail={
                "status_code": collection.status_code,
                "status": collection_body.get("status"),
                "provider_results": provider_results,
                "stored_rows": stored_rows,
            },
            required=False,
            latency_ms=collection_ms,
        )
        evidence["lifecycle"]["public_feed"] = {
            "status": collection_body.get("status"),
            "persisted_rows": persisted_rows,
            "stored_rows": stored_rows,
        }

        analyze, analyze_ms = _timed_call(
            client.get, "/core/analyze?symbol=BTC/USDT&offline=true", headers=headers
        )
        analyze_body = analyze.json()
        signal = analyze_body.get("signal", {})
        _check(
            checks,
            "core_analysis_executed",
            analyze.status_code == 200 and signal.get("action") in {"buy", "sell", "hold"},
            detail={
                "status_code": analyze.status_code,
                "action": signal.get("action"),
                "confidence": signal.get("confidence"),
                "status": signal.get("status"),
                "data_quality": analyze_body.get("snapshot", {}).get("data_quality", {}).get("1h", {}),
            },
            latency_ms=analyze_ms,
        )
        evidence["lifecycle"]["analysis_action"] = signal.get("action")
        evidence["lifecycle"]["analysis_confidence"] = signal.get("confidence")

        hold_vote = aggregate_model_votes(
            [],
            settings.ENSEMBLE_WEIGHTS,
            minimum_available_weight=0.40,
            minimum_action_confidence=settings.MIN_CONFIDENCE_THRESHOLD,
        )
        _check(
            checks,
            "model_voting_fail_closed_hold",
            hold_vote.get("action") == "hold" and hold_vote.get("status") == "no_ready_models",
            detail=hold_vote,
        )
        evidence["lifecycle"]["hold_vote"] = hold_vote

        logs, logs_ms = _timed_call(client.get, "/logs", headers=headers)
        _check(
            checks,
            "logs_endpoint",
            logs.status_code == 200 and isinstance(logs.json().get("logs"), list),
            detail={"status_code": logs.status_code, "count": len(logs.json().get("logs", []))},
            latency_ms=logs_ms,
        )

        invalid, invalid_ms = _timed_call(
            client.post,
            "/order",
            headers=headers,
            json={"symbol": "BTC/USDT", "action": "buy", "order_type": "market", "quantity": -1, "price": 40000},
        )
        _check(
            checks,
            "invalid_quantity_rejected",
            invalid.status_code in {400, 422},
            detail={"status_code": invalid.status_code, "body": invalid.json()},
            latency_ms=invalid_ms,
        )

        order_payload = {
            "symbol": "BTC/USDT",
            "action": "buy",
            "order_type": "market",
            "quantity": 0.001,
            "price": 40000.0,
        }
        pending, pending_ms = _timed_call(client.post, "/order", headers=headers, json=order_payload)
        pending_body = pending.json()
        token = pending_body.get("confirmation_token")
        _check(
            checks,
            "buy_requires_confirmation",
            pending.status_code == 200
            and pending_body.get("status") == "pending_confirmation"
            and bool(token),
            detail={"status_code": pending.status_code, "status": pending_body.get("status"), "order": pending_body.get("order")},
            latency_ms=pending_ms,
        )

        duplicate, duplicate_ms = _timed_call(client.post, "/order", headers=headers, json=order_payload)
        duplicate_body = duplicate.json()
        _check(
            checks,
            "duplicate_pending_order_deduplicated",
            duplicate.status_code == 200
            and duplicate_body.get("deduplicated") is True
            and duplicate_body.get("confirmation_token") == token,
            detail={"status_code": duplicate.status_code, "deduplicated": duplicate_body.get("deduplicated")},
            latency_ms=duplicate_ms,
        )

        confirmed, confirmed_ms = _timed_call(
            client.post,
            "/order/confirm",
            headers=headers,
            json={"confirmation_token": token, "approved": True},
        )
        confirmed_body = confirmed.json()
        execution = confirmed_body.get("execution", {})
        positions = db_manager.get_open_positions("default_account")
        _check(
            checks,
            "buy_confirmed_and_position_persisted",
            confirmed.status_code == 200
            and confirmed_body.get("status") == "success"
            and float(execution.get("commission", 0)) > 0
            and len(positions) == 1,
            detail={
                "status_code": confirmed.status_code,
                "execution": execution,
                "position": {
                    "symbol": positions[0].symbol,
                    "quantity": float(positions[0].quantity),
                    "entry_price": float(positions[0].entry_price),
                }
                if positions
                else None,
            },
            latency_ms=confirmed_ms,
        )
        evidence["lifecycle"]["buy"] = {
            "execution": execution,
            "position_quantity": float(positions[0].quantity) if positions else None,
        }

        unknown, unknown_ms = _timed_call(
            client.post,
            "/order/confirm",
            headers=headers,
            json={"confirmation_token": "unknown-b7-token", "approved": True},
        )
        _check(
            checks,
            "unknown_confirmation_rejected",
            unknown.status_code in {400, 404},
            detail={"status_code": unknown.status_code, "body": unknown.json()},
            latency_ms=unknown_ms,
        )

        persisted_before_restart = len(db_manager.get_open_runtime_positions("default_account"))
        _stop(client)
        client = None
        app = None

        client, app = _start(settings)
        runtime2 = app.state.runtime
        db_manager2 = runtime2.db_manager
        headers2 = _login(client, password)
        restored_positions = db_manager2.get_open_runtime_positions("default_account")
        _check(
            checks,
            "position_survives_runtime_restart",
            persisted_before_restart == 1 and len(restored_positions) == 1,
            detail={
                "before_restart": persisted_before_restart,
                "after_restart": len(restored_positions),
                "symbol": restored_positions[0].symbol if restored_positions else None,
            },
        )

        if restored_positions:
            position = restored_positions[0]
            sell_pending, sell_pending_ms = _timed_call(
                client.post,
                "/order",
                headers=headers2,
                json={
                    "symbol": position.symbol,
                    "action": "sell",
                    "order_type": "market",
                    "quantity": float(position.quantity),
                    "price": 40000.0,
                },
            )
            sell_pending_body = sell_pending.json()
            sell_token = sell_pending_body.get("confirmation_token")
            _check(
                checks,
                "manual_sell_requires_confirmation",
                sell_pending.status_code == 200
                and sell_pending_body.get("status") == "pending_confirmation"
                and sell_pending_body.get("kind") == "exit"
                and bool(sell_token),
                detail={
                    "status_code": sell_pending.status_code,
                    "status": sell_pending_body.get("status"),
                    "kind": sell_pending_body.get("kind"),
                },
                latency_ms=sell_pending_ms,
            )
            sell_confirmed, sell_confirmed_ms = _timed_call(
                client.post,
                "/order/confirm",
                headers=headers2,
                json={"confirmation_token": sell_token, "approved": True},
            )
            exit_result = sell_confirmed.json()
            remaining = db_manager2.get_open_runtime_positions("default_account")
            _check(
                checks,
                "manual_sell_reduces_position",
                sell_confirmed.status_code == 200
                and exit_result.get("status") == "success"
                and len(remaining) == 0,
                detail={
                    "status_code": sell_confirmed.status_code,
                    "status": exit_result.get("status"),
                    "reason": exit_result.get("reason"),
                    "execution": exit_result.get("execution"),
                },
                latency_ms=sell_confirmed_ms,
            )
            evidence["lifecycle"]["sell"] = {
                "status": exit_result.get("status"),
                "execution": exit_result.get("execution"),
            }
        else:
            _check(checks, "manual_sell_reduces_position", False, detail="no restored position", required=False)

        final_snapshot = db_manager2.get_verified_risk_periods("default_account", datetime.now(timezone.utc))
        _check(
            checks,
            "ledger_complete_after_close",
            final_snapshot is not None and final_snapshot.get("complete") is True,
            detail={"complete": final_snapshot.get("complete") if final_snapshot else None},
        )

        status_after, status_after_ms = _timed_call(client.get, "/status", headers=headers2)
        _check(
            checks,
            "status_after_lifecycle",
            status_after.status_code == 200 and status_after.json().get("open_positions") == [],
            detail={"status_code": status_after.status_code, "open_positions": status_after.json().get("open_positions")},
            latency_ms=status_after_ms,
        )
    except Exception as exc:  # Evidence must record the failure, not hide it.
        _check(
            checks,
            "harness_completed",
            False,
            detail={"exception": type(exc).__name__, "message": str(exc)[:500]},
        )
    finally:
        if client is not None:
            try:
                _stop(client)
            except Exception as exc:
                _check(checks, "clean_shutdown", False, detail=str(exc)[:300], required=False)
        evidence["finished_at"] = datetime.now(timezone.utc).isoformat()
        evidence["duration_seconds"] = round(
            (
                datetime.fromisoformat(evidence["finished_at"])
                - datetime.fromisoformat(evidence["started_at"])
            ).total_seconds(),
            2,
        )
        evidence["summary"] = {
            "passed": sum(item["status"] == "PASSED" for item in checks),
            "failed": sum(item["status"] == "FAILED" for item in checks),
            "skipped": sum(item["status"] == "SKIPPED" for item in checks),
        }
        evidence["verdict"] = "PASSED" if evidence["summary"]["failed"] == 0 else "FAILED"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        try:
            shutil.rmtree(run_dir)
        except OSError:
            pass

    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "docs" / "evidence" / "b7_functional_validation.json",
    )
    args = parser.parse_args()
    evidence = run_validation(args.output)
    print(json.dumps(evidence["summary"], indent=2))
    print(f"verdict={evidence['verdict']} output={args.output}")
    return 0 if evidence["verdict"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())

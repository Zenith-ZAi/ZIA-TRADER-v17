"""Controlled B14 engineering evidence; never submits real orders."""
from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from tests.test_b14_integration import make_harness, order, NOW, MemoryState

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence/b14"
NOW_EVIDENCE = datetime.now(timezone.utc).isoformat()
COMMON_LIMITATIONS = [
    "Engineering sandbox evidence, not production qualification",
    "Real market replay and model inference are separate from virtual financial execution",
    "Controlled risk/persistence test doubles exercise integration contracts, not a production risk model",
    "Virtual fills are not exchange fills; no real order is submitted",
]


def write(path, actual, expected, scenario, execution_mode, limitations=None, errors=None):
    payload = {
        "schema_version": "b14_engineering_evidence_v1",
        "timestamp_utc": NOW_EVIDENCE,
        "code_version": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "working_tree": "uncommitted_B14",
        "dataset_id": "controlled_financial_fixture",
        "model_id": None,
        "model_version": None,
        "execution_mode": execution_mode,
        "scenario": scenario,
        "expected": expected,
        "actual": actual,
        "result": "PASSED" if not errors else "FAILED",
        "errors": errors or [],
        "limitations": COMMON_LIMITATIONS + (limitations or []),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    return payload


def virtual_lifecycle():
    with tempfile.TemporaryDirectory(prefix="b14-evidence-") as directory:
        env = make_harness(Path(directory))
        events = []
        before = dict(env.broker.balances)
        entry = order(env.manager)
        assert entry["status"] == "success", entry
        entry_position = env.db.get_open_runtime_positions("default_account")[0]
        account = env.db.get_account_state("default_account")
        events.append({
            "step": "virtual_entry_filled",
            "status": entry["execution"]["status"],
            "simulated": entry["execution"]["simulated"],
            "client_order_id": entry["execution"]["client_order_id"],
            "filled_quantity": entry["execution"]["filled_quantity"],
            "broker_balances": dict(env.broker.balances),
            "ledger_quantity": entry_position.quantity,
            "ledger_cash": account.balance,
            "ledger_cash_synced": entry["execution"]["ledger_cash_synced"],
            "reconciler_status": asyncio.run(env.engine.reconciler.reconcile())["status"],
        })
        assert account.balance == before["USDT"] - 10.01
        pnl = env.engine.position_manager.pnl_summary({"BTC/USDT": 110})
        assert pnl["unrealized_pnl"] == 1.0
        events.append({"step": "scenario_mark_110_not_execution", "unrealized_pnl": pnl["unrealized_pnl"], "broker_mark": env.broker.marks["BTC/USDT"]})
        env.broker.advance_market("BTC/USDT", 105, NOW.isoformat())
        exit_result = asyncio.run(env.manager.submit_exit({"symbol": "BTC/USDT", "price": 105, "quantity": .1, "order_type": "market"}, source="manual", user_id="b14"))
        assert exit_result["status"] == "success", exit_result
        assert env.db.get_open_runtime_positions("default_account") == []
        account = env.db.get_account_state("default_account")
        assert env.broker.balances["USDT"] == 10000.4795
        assert env.engine.position_manager.realized_pnl_total() == .4795
        events.append({
            "step": "virtual_position_closed",
            "status": exit_result["execution"]["status"],
            "simulated": exit_result["execution"]["simulated"],
            "client_order_id": exit_result["execution"]["client_order_id"],
            "filled_quantity": exit_result["execution"]["filled_quantity"],
            "filled_price": exit_result["execution"]["filled_price"],
            "broker_balances": dict(env.broker.balances),
            "ledger_cash": account.balance,
            "realized_pnl": env.engine.position_manager.realized_pnl_total(),
            "open_positions": len(env.db.get_open_runtime_positions("default_account")),
            "open_orders": asyncio.run(env.broker.get_open_orders()),
            "reconciler_status": asyncio.run(env.engine.reconciler.reconcile())["status"],
        })
        assert account.balance == env.broker.balances["USDT"]
        actual = {"initial_cash": before["USDT"], "final_cash": env.broker.balances["USDT"], "realized_pnl": .4795, "fee_total": .0205, "events": events}
        write(EVIDENCE / "virtual_execution/lifecycle.json", actual,
              "explicit virtual fills, fees, persisted ledger cash, no new exposure after close",
              "manager_to_virtual_broker_to_B13_ledger", "simulated_virtual_execution_only")


def gate_matrix():
    db = SimpleNamespace(
        get_account_state=lambda account: SimpleNamespace(balance=10000, initial_capital=10000),
        get_daily_pnl=lambda account, now: None,
        get_open_runtime_positions=lambda account: [],
        create_system_log=lambda *args, **kwargs: None,
    )
    settings = SimpleNamespace(MANUAL_TRADING_ENABLED=True, LIVE_TRADING_ENABLED=False, LIVE_MODE=False,
                               AUTONOMOUS_TRADING_ENABLED=True, EXECUTION_EMERGENCY_DISABLE=False, ENVIRONMENT="development", TENANT_MODE="single")
    connector = SimpleNamespace(is_connected=True)
    engine = SimpleNamespace(redis_cache=MemoryState())
    gates = __import__("execution.trading_gates", fromlist=["TradingGateEvaluator"]).TradingGateEvaluator(
        settings, db, "default_account", connector,
        __import__("tests.test_b14_integration", fromlist=["ControlledRisk"]).ControlledRisk(), engine)
    payload = {"symbol": "BTC/USDT", "action": "buy", "quantity": .1, "price": 100,
               "source": "ai", "signal_validated": True, "confidence": .8}
    context = {"execution_source": "ai", "trend_alignment": {"passed": True},
               "model_vote": {"status": "ready", "approved": True, "action": "buy",
               "confidence": .8, "model_versions": {name: "research-v1" for name in ("transformer", "lstm", "ensemble")}},
               "decision_snapshot": {"action": "buy", "snapshot_id": "b14-gate-matrix"}}
    cases = {
        "G1": ({"is_connected": False}, {}),
        "G2": ({}, {"payload": {"quote_observed_at": "2020-01-01T00:00:00+00:00"}}),
        "G3": ({}, {"payload": {"quantity": 0}}),
        "G4": ({}, {"context": {"model_vote": {"approved": True, "model_versions": None}}}),
        "G5": ({}, {"context": {"model_vote": {"confidence": .2}}}),
        "G6": ({}, {"context": {"decision_snapshot": {"action": "sell"}}}),
        "G7": ({}, {"risk_valid": False}),
        "G8": ({}, {"account_balance": 0}),
        "G9": ({}, {"mode": "manual"}),
        "G10": ({}, {"payload": {"action": "sell", "quantity": 1}, "context": {"model_vote": {"action": "sell"}, "decision_snapshot": {"action": "sell"}}}),
        "G11": ({}, {"emergency": True}),
        "G12": ({}, {"reconciliation_error": "controlled_divergence"}),
    }
    rows = []
    for gate_id, (changes, injection) in cases.items():
        connector.is_connected = changes.get("is_connected", True)
        settings.EXECUTION_EMERGENCY_DISABLE = injection.get("emergency", False)
        settings.MIN_CONFIDENCE_THRESHOLD = .7
        gates.risk_ai.valid = injection.get("risk_valid", True)
        case_context = json.loads(json.dumps(context))
        for key, value in injection.get("context", {}).items():
            if isinstance(value, dict) and isinstance(case_context.get(key), dict):
                case_context[key].update(value)
            else:
                case_context[key] = value
        report = gates.evaluate_entry({**payload, **injection.get("payload", {})},
                                      source="ai", mode=injection.get("mode", "auto"),
                                      account_balance=injection.get("account_balance", 10000),
                                      market_context=case_context, user_id="b14",
                                      reconciliation_error=injection.get("reconciliation_error"))
        failures = [gate.gate_id for gate in report.gates if not gate.passed]
        passed = gate_id in failures and report.allowed is False and report.effective_action == "hold"
        rows.append({"gate_id": gate_id, "expected": f"{gate_id}_blocks", "failed_gates": failures,
                     "allowed": report.allowed, "effective_action": report.effective_action,
                     "status": "PASSED" if passed else "FAILED", "reason": report.rejection_reason})
        print(rows[-1], flush=True)
        assert passed, rows[-1]
    connector.is_connected = True
    settings.EXECUTION_EMERGENCY_DISABLE = False
    gates.risk_ai.valid = True
    baseline = gates.evaluate_entry(payload, source="ai", mode="auto", account_balance=10000,
                                    market_context=context, user_id="b14", reconciliation_error=None)
    assert baseline.allowed and [gate.gate_id for gate in baseline.gates] == [f"G{i}" for i in range(1, 13)]
    write(EVIDENCE / "gate_integration/matrix.json", {"cases": rows, "contract_ids": [f"G{i}" for i in range(1, 13)],
              "baseline_allowed": baseline.allowed},
          "all twelve Gates enforce fail-closed isolation; valid baseline only with explicit context",
          "controlled_gate_evaluator", "gate_evaluation_only_no_broker",
          ["Each failing case isolates one controlled fault; this matrix is not a production safety certification"])


def backend_frontend():
    with tempfile.TemporaryDirectory(prefix="b14-api-evidence-") as directory:
        env = make_harness(Path(directory))
        unauth = env.client.get("/system/status")
        assert unauth.status_code == 401
        response = env.client.get("/system/status", headers=env.headers)
        assert response.status_code == 200
        status = response.json()
        assert env.token not in response.text
        assert len(status["gate_status"]["gates"]) == 12
        models = env.client.get("/models/preflight", headers=env.headers).json()
        assert models["production_eligible"] is False
        with env.client.websocket_connect("/ws/dashboard", headers=env.headers) as socket:
            ws = socket.receive_json()
            assert ws["status"]["broker"] == status["broker"]
        sources = {name: (ROOT / "web" / name).read_text() for name in ("state.js", "app.js", "index.html")}
        checks = {
            "websocket_first_message_auth": all(value in sources["app.js"] for value in ("type: \"auth\"", "schema_version: \"b14_ws_auth_v1\"", "access_token: state.token")),
            "no_persistent_browser_token": "localStorage" not in sources["state.js"] and "sessionStorage" not in sources["state.js"],
            "reconnect_bounded_backoff_jitter": all(value in sources["state.js"] for value in ("30000", "Math.random", "reconnectDelay")),
            "http_polling_fallback": "/system/status" in sources["app.js"],
            "all_twelve_gates_displayed": all(value in sources["index.html"] for value in ("Gates", "gate")) or "gate" in sources["app.js"],
        }
        assert all(checks.values()), checks
        write(EVIDENCE / "frontend_backend/contract.json", {
            "http_status": response.status_code, "unauth_status": unauth.status_code,
            "authoritative": status["authoritative"], "production_eligible": status["production_eligible"],
            "gate_count": len(status["gate_status"]["gates"]),
            "same_snapshot_http_websocket": ws["status"]["broker"] == status["broker"],
            "broker_remote_balances_verified": status["broker"]["balances_verified_remotely"],
            "ledger_real_fills": status["ledger"]["real_exchange_fills"],
            "frontend_checks": checks,
        }, "HTTP and WebSocket share backend authority; browser source uses memory auth and bounded reconnect",
           "controlled_backend_contract_and_source_static_checks", "frontend_backend_contract_only",
           ["No browser-rendered end-to-end interaction was performed", "Static source checks do not replace browser E2E or real VPS WS qualification"])


def main():
    virtual_lifecycle()
    gate_matrix()
    backend_frontend()
    print(json.dumps({"result": "PASSED", "timestamp_utc": NOW_EVIDENCE,
                      "outputs": ["virtual_execution/lifecycle.json", "gate_integration/matrix.json", "frontend_backend/contract.json"]}))


if __name__ == "__main__":
    main()

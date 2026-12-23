"""B19.1 — runtime integration probe (Sandbox, SQLite temporário, sem rede).

Sobe a app real pela factory padrão (`build_application_runtime`), inicia o
motor principal via API e registra quais componentes do backend/IA existem
de fato no objeto `trading_manager`, com tipo e estado. Também registra as
rotas da API (OpenAPI) para o contrato frontend/backend.

Saída: JSON em docs/evidence/b191/runtime_integration_probe.json.
Não envia ordens reais; LIVE_TRADING_ENABLED fica desligado.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("SECRET_KEY", "b191-probe-" + "p" * 32)
os.environ["LIVE_TRADING_ENABLED"] = "false"
os.environ["AUTO_START_ENGINES"] = "false"

tmp = Path(tempfile.mkdtemp(prefix="b191-probe-"))
os.environ["DATABASE_URL"] = f"sqlite:///{tmp / 'zia.db'}"
os.environ["REQUIRE_PERSISTENT_DATABASE"] = "false"
os.environ["REQUIRE_PERSISTENT_REDIS"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from api.application import create_app  # noqa: E402
from config.settings import Settings  # noqa: E402

COMPONENTS = {
    "db_manager": "PostgreSQL/SQLite manager",
    "redis_cache": "Redis",
    "news_processor": "Market intelligence/news",
    "market_connector": "Market data adapter",
    "exchange_connector": "Exchange adapter",
    "execution_engine": "Execution engine",
    "reconciler": "Reconciliation",
    "order_manager": "OrderManager",
    "command_manager": "Command manager",
    "trading_engine": "Strategy/decision engine (RoboTraderUnified)",
    "sniper_engine": "Sniper engine",
    "runtime_registry": "Runtime config registry",
    "whale_detector": "Whale/market intelligence",
    "http_client": "External API HTTP client",
}
TRADING_ATTRS = {
    "transformer_model": "Transformer",
    "lstm_model": "LSTM",
    "ensemble_model": "Ensemble",
    "feature_pipeline": "Feature engineering",
    "risk_ai": "Risk AI",
    "order_manager": "OrderManager (engine ref)",
    "db_manager": "Persistence (engine ref)",
    "neural_models_ready": "Neural readiness flag",
    "neural_production_eligible": "Neural production-eligible flag",
    "neural_model_versions": "Neural model versions (registry-verified)",
    "pre_market_gate": "Model preflight gate",
    "regime_detector": "Market regime detector",
    "trend_alignment_filter": "Trend alignment",
    "pattern_memory": "Pattern memory",
    "event_guard": "Economic event guard",
    "cost_aware_executor": "Cost-aware executor",
    "data_feed": "Multi-timeframe feed",
}


def describe(obj):
    if obj is None:
        return {"present": False}
    if isinstance(obj, (bool, str, int, float, dict, list)):
        return {"present": True, "value": obj if not isinstance(obj, str) or len(obj) < 200 else obj[:200]}
    return {"present": True, "type": f"{type(obj).__module__}.{type(obj).__qualname__}"}


def main():
    settings = Settings(AUTO_START_ENGINES=False, SNIPER_ENABLED=False, LIVE_TRADING_ENABLED=False)
    app = create_app(settings)
    report: dict = {"tmp_db": str(tmp / "zia.db"), "components": {}, "engine_attributes": {}, "api": {}}
    with TestClient(app) as client:
        runtime = app.state.runtime
        manager = runtime.trading_manager
        for attr, label in COMPONENTS.items():
            entry = describe(getattr(manager, attr, None))
            entry["label"] = label
            report["components"][attr] = entry
        report["components"]["exchange_connector_is_market_connector"] = (
            manager.exchange_connector is manager.market_connector
        )
        engine = getattr(manager, "trading_engine", None)
        if engine is not None:
            for attr, label in TRADING_ATTRS.items():
                entry = describe(getattr(engine, attr, None))
                entry["label"] = label
                report["engine_attributes"][attr] = entry
            report["engine_attributes"]["all_engine_attrs"] = sorted(
                a for a in vars(engine) if not a.startswith("__")
            )
        report["dialect"] = manager.db_manager.engine.dialect.name if hasattr(manager.db_manager, "engine") else None
        report["redis_backend"] = getattr(getattr(manager, "redis_cache", None), "backend", None) or str(
            getattr(getattr(manager, "redis_cache", None), "backend_name", "")
        )
        ready = client.get("/readyz")
        report["api"]["readyz"] = {"status": ready.status_code, "body": ready.json() if ready.status_code < 500 else None}
        status = client.get("/system/status")
        report["api"]["system_status_unauth"] = status.status_code
        started = client.post("/engines/trading/start")
        report["api"]["engine_start_unauth"] = started.status_code
        schema = client.get("/openapi.json").json()
        routes = sorted(
            f"{method.upper()} {path}"
            for path, ops in schema.get("paths", {}).items()
            for method in ops
        )
        report["api"]["routes"] = routes
    report["engine_started_tasks"] = list(getattr(app.state, "engine_tasks", {}).keys())
    out = ROOT / "docs/evidence/b191"
    out.mkdir(parents=True, exist_ok=True)
    (out / "runtime_integration_probe.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    missing = [k for k, v in report["components"].items() if isinstance(v, dict) and not v["present"]]
    missing_engine = [k for k, v in report["engine_attributes"].items() if isinstance(v, dict) and not v.get("present", True)]
    print("manager components:", len(report["components"]), "missing:", missing)
    print("engine attrs:", len(report["engine_attributes"]), "missing:", missing_engine)
    print("readyz:", report["api"]["readyz"]["status"], "routes:", len(routes))


if __name__ == "__main__":
    main()

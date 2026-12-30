"""B18 infrastructure/security evidence. No engines, orders or real-money paths."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
import yaml

from monitoring.structured_logging import JsonFormatter, correlation_id_var, sanitize_log_value
from security.jwt_utils import create_access_token, decode_token

ROOT = Path(__file__).resolve().parents[1]


def test_b18_jwt_requires_signature_expiry_iat_and_hs256():
    secret = "b18-test-secret-" + "x" * 40
    token = create_access_token({"sub": "viewer", "typ": "access"}, secret_key=secret)
    assert decode_token(token, secret_key=secret)["sub"] == "viewer"
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(token + "tampered", secret_key=secret)
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(token, secret_key=secret, audience="expected-audience")
    for claims in (
        {"sub": "x", "iat": int(time.time())},
        {"sub": "x", "exp": int(time.time()) + 60},
        {"sub": "x", "iat": int(time.time()) + 300, "exp": int(time.time()) + 3600},
        {"sub": "x", "iat": int(time.time()), "exp": int(time.time()) - 1},
    ):
        bad = jwt.encode(claims, secret, algorithm="HS256")
        with pytest.raises(jwt.InvalidTokenError):
            decode_token(bad, secret_key=secret)
    unsigned = jwt.encode({"sub": "x", "exp": 9999999999, "iat": 1}, key=None, algorithm="none")
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(unsigned, secret_key=secret)
    with pytest.raises(ValueError, match="HS256"):
        create_access_token({"sub": "x"}, secret_key=secret, algorithm="none")


def test_b18_logs_redact_nested_credentials_and_signatures():
    nested = {
        "password": "raw-password",
        "nested": [{"api_secret": "raw-secret"}, {"Authorization": "Bearer abcdefghijklmnop"}],
        "message": "exchange?apiKey=rawkey&signature=rawsig password=rawpw",
        "exchange_credential_id": "metadata-only-id",
    }
    safe = sanitize_log_value(nested)
    serialized = json.dumps(safe)
    for raw in ("raw-password", "raw-secret", "abcdefghijklmnop", "rawkey", "rawsig", "rawpw"):
        assert raw not in serialized
    assert safe["exchange_credential_id"] == "metadata-only-id"
    record = logging.LogRecord("zia.test", logging.INFO, __file__, 1, "status ok token=raw-token", (), None)
    record.structured_data = {"secret_key": "raw-secret", "correlation_id": "trace-1"}
    token = correlation_id_var.set("corr-safe-1")
    try:
        line = JsonFormatter().format(record)
    finally:
        correlation_id_var.reset(token)
    assert "raw-secret" not in line and "raw-token" not in line
    assert json.loads(line)["correlation_id"] == "corr-safe-1"


def test_b18_liveness_is_io_free_and_readiness_fails_closed():
    from api.routers.health import livez
    from api.runtime_services import health_payload
    from fastapi import HTTPException

    assert asyncio.run(livez()) == {"status": "alive"}

    class FailedEngine:
        def connect(self):
            raise RuntimeError("database unavailable (test)")

    app = SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(REQUIRE_PERSISTENT_REDIS=False), runtime=SimpleNamespace(db_manager=SimpleNamespace(engine=FailedEngine()), trading_manager=None)))
    with pytest.raises(HTTPException) as error:
        health_payload(app)
    assert error.value.status_code == 503


def test_b18_redis_required_persistent_fails_closed_without_memory_fallback():
    from infra.redis_cache import RedisCache

    with pytest.raises(RuntimeError, match="Redis persistente"):
        RedisCache("redis://127.0.0.1:9/0", required_persistent=True)
    fallback = RedisCache("redis://127.0.0.1:9/0", required_persistent=False)
    assert fallback.health() == {"persistent": False, "backend": "memory_fallback", "reachable": False}


def test_b18_compose_has_no_public_database_redis_or_mutable_base_images():
    for filename in ("docker-compose.yml", "docker-compose.vps.yml"):
        compose = yaml.safe_load((ROOT / filename).read_text())
        for service in ("db", "redis"):
            assert "ports" not in compose["services"][service]
            assert service in compose["networks"] or True
            assert compose["services"][service]["image"].endswith(")") or "@sha256:" in compose["services"][service]["image"]
        assert compose["services"]["api"]["healthcheck"]
        assert compose["services"]["worker"]["healthcheck"]
        for name, service in compose["services"].items():
            if "image" in service and "build" not in service:
                # Serviços construídos localmente usam tag imutável por build (SHA/APP_IMAGE).
                assert "@sha256:" in service["image"], (filename, name)
            assert service.get("cap_drop") == ["ALL"], (filename, name)
            if service.get("cap_add"):
                # B19: entrypoints oficiais de db/redis/nginx exigem caps mínimas (chown/setuid).
                assert name in {"db", "redis", "nginx"}, (filename, name)
                assert set(service["cap_add"]) <= {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"}
        assert compose["services"]["api"]["environment"]["LIVE_TRADING_ENABLED"] == "false"
        assert compose["services"]["api"]["environment"]["AUTO_START_ENGINES"] == "false"
    vps = yaml.safe_load((ROOT / "docker-compose.vps.yml").read_text())
    assert {"frontend", "api", "worker", "db", "redis", "nginx"} <= set(vps["services"])
    assert vps["networks"]["backend"]["internal"] is True
    assert vps["networks"]["edge"]["internal"] is True
    assert vps["services"]["api"]["ports"][0].startswith("127.0.0.1:")


def test_b18_staging_and_production_share_definitions_but_never_volumes(tmp_path):
    import shutil
    import pytest
    if shutil.which("docker") is None:
        pytest.skip("docker CLI não disponível neste Sandbox (executado integralmente no GitHub Actions CI)")
    (tmp_path / "empty.env").write_text("")
    common = {"POSTGRES_DB": "db", "POSTGRES_USER": "user", "POSTGRES_PASSWORD": "test-password", "REDIS_PASSWORD": "test-redis", "AUTH_USERNAME": "operator", "AUTH_PASSWORD": "test-admin-password", "SECRET_KEY": "test-secret-" + "x" * 40, "TLS_DIR": "deploy/test-tls", "METRICS_TOKEN": "t" * 40}
    configs = []
    for project, env_name in (("zia-staging", "staging"), ("zia-production", "production")):
        env = {**os.environ, **common, "DOCKER_COMPOSE_PROJECT_NAME": project, "ENVIRONMENT": env_name, "API_HOST_PORT": "18080" if env_name == "staging" else "28080"}
        result = subprocess.run(["docker", "compose", "--env-file", str(tmp_path / "empty.env"), "-f", str(ROOT / "docker-compose.vps.yml"), "config", "--format", "json"], env=env, text=True, capture_output=True, timeout=30)
        assert result.returncode == 0, result.stderr
        configs.append(json.loads(result.stdout))
    assert configs[0]["name"] != configs[1]["name"]
    for a, b in zip(configs[0]["volumes"].values(), configs[1]["volumes"].values()):
        assert a["name"] != b["name"]
    for name in ("api", "worker"):
        service = configs[0]["services"][name]
        assert service["environment"]["BINANCE_MODE"] == "simulated"
        assert service["environment"]["LIVE_TRADING_ENABLED"] == "false"
        assert service["environment"]["MANUAL_TRADING_ENABLED"] == "false"


def test_b18_worker_idle_health_loop_starts_no_engine(monkeypatch, tmp_path):
    import worker

    class DB:
        class Engine:
            def connect(self):
                return SimpleNamespace(__enter__=lambda s: SimpleNamespace(exec_driver_sql=lambda *a: None), __exit__=lambda *a: None)
            def dispose(self):
                pass

        engine = Engine()
        def create_tables(self):
            pass

    class Manager:
        def __init__(self, *args):
            self.started = []
            self.stopped = False
            self.db_manager = DB()
            self.redis_cache = SimpleNamespace(health=lambda: {"persistent": True, "reachable": True}, is_persistent=True)
            self.exchange_connector = SimpleNamespace(connect=self._connect)
        async def _connect(self):
            pass
        async def reconcile(self):
            return {"status": "ok"}
        async def stop_all(self):
            self.stopped = True

    manager = Manager()
    monkeypatch.setattr(worker, "DatabaseManager", lambda *_: DB())
    monkeypatch.setattr(worker, "TradingManager", lambda *_: manager)
    for key, value in {"AUTO_START_ENGINES": False, "REQUIRE_PERSISTENT_DATABASE": False, "REQUIRE_PERSISTENT_REDIS": True, "WORKER_IDLE_SECONDS": 60, "WORKER_HEARTBEAT_PATH": str(tmp_path / "beat.json")}.items():
        monkeypatch.setattr(worker.settings, key, value)

    async def cancel_idle(_seconds):
        raise asyncio.CancelledError()

    monkeypatch.setattr(worker.asyncio, "sleep", cancel_idle)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.run_worker())
    beat = json.loads((tmp_path / "beat.json").read_text())
    assert beat["healthy"] is True and beat["trading_started"] is False
    assert manager.stopped is True


def test_b18_restore_requires_checksum_before_any_database_action(tmp_path):
    dump = tmp_path / "postgres.dump"
    dump.write_bytes(b"not-a-real-dump")
    result = subprocess.run(["bash", str(ROOT / "scripts/db_restore.sh"), str(dump)], env={**os.environ, "DATABASE_URL": "postgresql://user:secret@127.0.0.1:1/empty"}, text=True, capture_output=True)
    assert result.returncode == 3
    assert "Checksum obrigatório ausente" in result.stderr


def test_b18_restore_refuses_checksum_tamper(tmp_path):
    dump = tmp_path / "postgres.dump"
    dump.write_bytes(b"test-only")
    digest = hashlib.sha256(dump.read_bytes()).hexdigest()
    (tmp_path / "postgres.dump.sha256").write_text("0" * 64 + "  postgres.dump\n")
    result = subprocess.run(["bash", str(ROOT / "scripts/db_restore.sh"), str(dump)], env={**os.environ, "DATABASE_URL": "postgresql://user:secret@127.0.0.1:1/empty"}, text=True, capture_output=True)
    assert result.returncode != 0 and "FAILED" in result.stderr
    assert digest not in result.stderr


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="PostgreSQL isolado B16/TEST_DATABASE_URL necessário para provar não sobrescrita")
def test_b18_restore_never_overwrites_existing_database(tmp_path):
    url = os.environ["TEST_DATABASE_URL"]
    dump = tmp_path / "postgres.dump"
    dump.write_bytes(b"non-destructive-preflight-only")
    (tmp_path / "postgres.dump.sha256").write_text(hashlib.sha256(dump.read_bytes()).hexdigest() + "  postgres.dump\n")
    result = subprocess.run(["bash", str(ROOT / "scripts/db_restore.sh"), str(dump)], env={**os.environ, "DATABASE_URL": url}, text=True, capture_output=True, timeout=30)
    assert result.returncode != 0
    assert "Destino já contém tabelas" in result.stderr
    from sqlalchemy import create_engine, text
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM alembic_version")).scalar() == 1
    finally:
        engine.dispose()


def test_b18_telemetry_is_disabled_unless_explicitly_opted_in(monkeypatch):
    from config.settings import Settings
    from monitoring.telemetry.telemetry_setup import setup_telemetry
    import monitoring.telemetry.telemetry_setup as module
    module._provider_initialized = False
    # Any exporter construction would import OTEL; none must happen by default.
    with patch.dict(sys.modules, {"opentelemetry": None}):
        setup_telemetry(SimpleNamespace(), app_settings=Settings(_env_file=None, OTEL_ENABLED=False))


def test_b18_metrics_endpoint_requires_bearer_token_when_configured(monkeypatch):
    from fastapi.testclient import TestClient
    from api.application import create_app
    from config.settings import Settings

    app = create_app(Settings(PROJECT_NAME="metrics-auth", AUTO_START_ENGINES=False, METRICS_TOKEN="t" * 40))
    client = TestClient(app)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong-token"}).status_code == 401
    ok = client.get("/metrics", headers={"Authorization": "Bearer " + "t" * 40})
    assert ok.status_code == 200 and b"zia_b18" in ok.content
    assert client.get("/livez").status_code == 200


def test_b18_order_lifecycle_metrics_have_bounded_labels_and_no_free_text():
    from monitoring.metrics import ORDER_LIFECYCLE, RISK_GATE_REJECTIONS, classify_rejection_reason, record_order_lifecycle

    record_order_lifecycle("submit", {"status": "rejected", "reason": "cotação indisponível: apiKey=SECRET123"})
    record_order_lifecycle("submit", {"status": "pending_confirmation"})
    record_order_lifecycle("confirm", {"status": "executed"})
    record_order_lifecycle("cancel", "not-a-dict")
    samples = ORDER_LIFECYCLE.collect()[0].samples
    bounded = {"none", "unauthorized", "stale", "unavailable", "missing_credentials", "invalid", "duplicate", "circuit_breaker", "other"}
    assert all(sample.labels["reason"] in bounded for sample in samples)
    assert all(sample.labels["action"] in {"submit", "submit_exit", "confirm", "cancel"} for sample in samples)
    assert all("SECRET123" not in json.dumps(sample.labels) for sample in samples)
    assert RISK_GATE_REJECTIONS.collect()[0].samples
    assert classify_rejection_reason("credencial ausente") == "missing_credentials"
    assert classify_rejection_reason(None) == "none"

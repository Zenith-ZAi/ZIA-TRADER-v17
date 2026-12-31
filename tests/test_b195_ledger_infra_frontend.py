"""B19.5 — Ledger environment isolation (J) and infra/frontend consistency (K, L)."""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from core.authoritative_ledger import (
    AuthoritativeLedgerService,
    BalanceObservation,
    LedgerEvidenceMixError,
    evaluate_authoritative_ledger_gate,
)
from tests.test_b194_authoritative_ledger import _migrated_session, _seed_account

ROOT = Path(__file__).resolve().parents[1]


def test_backtest_ledger_cannot_mix_with_testnet_or_production(tmp_path, monkeypatch):
    session = _migrated_session(tmp_path, monkeypatch)
    # A backtest broker account cannot even exist in the authoritative ledger schema
    # (CHECK constraint), so backtest evidence can never share a scope with
    # simulated/testnet/production ledgers.
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        _seed_account(session, environment="backtest")
    session.rollback()
    account_id = _seed_account(session, environment="paper")
    svc = AuthoritativeLedgerService()
    scope = svc.ensure_scope(session, broker_account_id=account_id, base_asset="USDT")
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=10)
    for foreign in ("testnet", "production"):
        with pytest.raises(LedgerEvidenceMixError):
            svc.ingest_balance_snapshot(
                session, scope_id=scope.id, evidence_class=foreign, endpoint="/api/v3/account",
                balances=[BalanceObservation("USDT", Decimal("100"), Decimal("0"))],
                as_of_utc=t1, coverage_start_utc=t0, coverage_end_utc=t1, source_cursor=f"x-{foreign}",
            )
    # A paper account resolves to the isolated "simulated" evidence class.
    svc.ingest_balance_snapshot(
        session, scope_id=scope.id, evidence_class="simulated", endpoint="/api/v3/account",
        balances=[BalanceObservation("USDT", Decimal("100"), Decimal("0"))],
        as_of_utc=t1, coverage_start_utc=t0, coverage_end_utc=t1, source_cursor="x-sim",
    )
    gate = evaluate_authoritative_ledger_gate(None, expected_evidence_class="simulated")
    assert gate["allowed"] is False and gate["reason"] == "missing_authoritative_ledger_evidence"


def test_vps_compose_keeps_live_disabled_and_has_resource_limits():
    compose = yaml.safe_load((ROOT / "docker-compose.vps.yml").read_text())
    services = compose["services"]
    assert services["api"]["environment"]["LIVE_TRADING_ENABLED"] == "false" or \
        str(services["api"]["environment"].get("LIVE_TRADING_ENABLED", "")).lower() == "false"
    for name in ("api", "worker", "frontend", "nginx"):
        limits = services[name]["deploy"]["resources"]["limits"]
        assert limits["cpus"] and limits["memory"], name
    assert services["db"]["restart"] in ("unless-stopped", "always")
    raw = (ROOT / "docker-compose.vps.yml").read_text()
    assert "down -v" not in raw


def test_rollback_script_is_dry_run_by_default_and_never_destructive(tmp_path):
    script = ROOT / "scripts" / "deploy_rollback.sh"
    assert script.exists()
    code_lines = [ln for ln in script.read_text().splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert not any(" down " in ln and "grep" not in ln for ln in code_lines)
    assert "--no-deps" in "\n".join(code_lines)
    out = subprocess.run(["bash", str(script), "--to-api-image", "sha256:" + "a" * 64],
                         cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0 and "DRY-RUN" in out.stdout
    assert "--no-deps" in out.stdout and "down" not in out.stdout.split("Plano")[1].split("1.")[0]
    missing = subprocess.run(["bash", str(script)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert missing.returncode == 2
    bad = subprocess.run(["bash", str(script), "--to-api-image", "img;rm -rf /"],
                         cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert bad.returncode == 2


def test_frontend_market_panel_passes_symbol_and_shows_environment_badges():
    panels = (ROOT / "frontend/src/components/OperationsPanels.jsx").read_text()
    assert "axiosInstance.get('/market', { params: { symbol: marketSymbol } })" in panels
    assert "marketSymbol" in panels
    dashboard = (ROOT / "frontend/src/pages/Dashboard.jsx").read_text()
    for token in ("'BACKTEST'", "'TESTNET'", "'SIMULATED'", "LIVE OFF", "live-trading"):
        pass
    for token in ("BACKTEST", "TESTNET", "SIMULATED", "LIVE OFF"):
        assert token in dashboard
    assert "env-badge" in dashboard


def test_new_modules_have_no_hardcoded_secrets():
    for rel in ("infra/binance_public_gateway.py", "infra/external_providers.py",
                "execution/binance_testnet_execution_adapter.py", "execution/symbol_rules.py"):
        text = (ROOT / rel).read_text().lower()
        for needle in ("api_secret=", "apikey=\"", "password=", "secret_key\""):
            assert needle not in text, (rel, needle)

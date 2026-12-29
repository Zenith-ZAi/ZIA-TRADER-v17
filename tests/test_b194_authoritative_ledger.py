from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from core.authoritative_ledger import (
    AuthoritativeLedgerService,
    BalanceObservation,
    LedgerEvidenceMixError,
    assert_no_mixed_evidence_classes,
    evaluate_authoritative_ledger_gate,
)
from database import BrokerAccountV1, TenantV1


def _migrated_session(tmp_path, monkeypatch):
    db_url = f"sqlite:///{tmp_path / 'b194_ledger.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("ENABLE_TIMESCALEDB_HYPERTABLES", "false")
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    engine = create_engine(db_url)

    @event.listens_for(engine, "connect")
    def _sqlite_guards(dbapi_connection, _record):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA recursive_triggers = ON")
        cur.close()

    return sessionmaker(bind=engine)()


def _seed_account(session, *, environment: str = "testnet") -> str:
    now = datetime.now(timezone.utc)
    tenant_id = str(uuid4())
    account_id = str(uuid4())
    session.add(TenantV1(id=tenant_id, name=f"t-{tenant_id[:6]}", status="active", created_at=now))
    session.flush()
    session.add(
        BrokerAccountV1(
            id=account_id,
            tenant_id=tenant_id,
            venue="binance",
            environment=environment,
            account_ref=f"ref-{account_id[:6]}",
            status="active",
            created_at=now,
        )
    )
    session.commit()
    return account_id


def test_evidence_class_separation_blocks_mixed_records():
    assert assert_no_mixed_evidence_classes(["testnet", "testnet"]) == "testnet"
    with pytest.raises(LedgerEvidenceMixError):
        assert_no_mixed_evidence_classes(["simulated", "testnet"])
    with pytest.raises(LedgerEvidenceMixError):
        assert_no_mixed_evidence_classes(["backtest", "production"])


def test_ledger_idempotent_ingestion_reconciliation_and_restart_recovery(tmp_path, monkeypatch):
    session = _migrated_session(tmp_path, monkeypatch)
    try:
        account_id = _seed_account(session, environment="testnet")
        svc = AuthoritativeLedgerService()
        scope = svc.ensure_scope(session, broker_account_id=account_id, base_asset="USDT")

        t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
        t1 = t0 + timedelta(minutes=10)
        t2 = t0 + timedelta(minutes=20)
        t3 = t0 + timedelta(minutes=30)
        t4 = t0 + timedelta(minutes=40)

        m_open, _ = svc.ingest_balance_snapshot(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            endpoint="/api/v3/account",
            balances=[
                BalanceObservation("USDT", Decimal("10000"), Decimal("0")),
                BalanceObservation("BTC", Decimal("0"), Decimal("0")),
            ],
            as_of_utc=t1,
            coverage_start_utc=t0,
            coverage_end_utc=t1,
            source_cursor="snap-open-1",
        )

        # Ingest fill + fee twice -> idempotent, must NOT double-count.
        for _ in range(2):
            svc.ingest_fill(
                session,
                scope_id=scope.id,
                evidence_class="testnet",
                source_event_id="trade-1001",
                venue_order_id="ord-1",
                venue_trade_id="trd-1",
                symbol="BTCUSDT",
                side="buy",
                base_asset="BTC",
                quote_asset="USDT",
                quantity=Decimal("0.1"),
                price=Decimal("50000"),
                occurred_at_utc=t2,
                source_sequence=1,
                fee_asset="USDT",
                fee_amount=Decimal("5"),
                raw_evidence_payload={"id": "trd-1", "qty": "0.1", "price": "50000"},
            )

        # External deposit + funding credit.
        svc.ingest_cashflow(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            source_event_id="dep-1",
            cashflow_kind="deposit",
            external_reference="tx-0xabc",
            asset="USDT",
            amount=Decimal("500"),
            occurred_at_utc=t2 + timedelta(minutes=2),
            source_sequence=2,
        )
        svc.ingest_funding(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            source_event_id="fund-1",
            asset="USDT",
            amount=Decimal("2.5"),
            funding_period_start_utc=t1,
            funding_period_end_utc=t3,
            funding_rate=Decimal("0.0001"),
            occurred_at_utc=t3,
            source_sequence=3,
        )

        # Expected closing: USDT = 10000 - 5000 - 5 + 500 + 2.5 = 5497.5; BTC = 0.1
        m_close, _ = svc.ingest_balance_snapshot(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            endpoint="/api/v3/account",
            balances=[
                BalanceObservation("USDT", Decimal("5497.5"), Decimal("0")),
                BalanceObservation("BTC", Decimal("0.1"), Decimal("0")),
            ],
            as_of_utc=t4,
            coverage_start_utc=t1,
            coverage_end_utc=t4,
            source_cursor="snap-close-1",
        )
        session.commit()

        verdict = svc.reconcile_period(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            opening_manifest_id=m_open.manifest_id,
            closing_manifest_id=m_close.manifest_id,
            now_utc=t4 + timedelta(seconds=60),
        )
        session.commit()

        assert verdict.balanced is True
        assert verdict.stale is False
        assert verdict.blocks_new_risk is False
        assert verdict.fact_count == 5  # 2 fill lines + 1 fee + 1 deposit + 1 funding
        assert verdict.discrepancies == {}
        assert verdict.closure_id is not None

        gate = evaluate_authoritative_ledger_gate(verdict, expected_evidence_class="testnet")
        assert gate["allowed"] is True

        # Mixing simulated gate expectation with testnet verdict must fail closed.
        mixed_gate = evaluate_authoritative_ledger_gate(verdict, expected_evidence_class="simulated")
        assert mixed_gate["allowed"] is False
        assert mixed_gate["reason"] == "mixed_financial_evidence_classes"

        # Restart recovery reconstructs state deterministically.
        recovered = svc.recover_scope_state(session, scope_id=scope.id)
        assert recovered["fact_count"] == 5
        assert recovered["manifest_count"] == 2
        assert abs(Decimal(recovered["latest_balances"]["USDT"]) - Decimal("5497.5")) < Decimal("1e-8")
        assert abs(Decimal(recovered["latest_balances"]["BTC"]) - Decimal("0.1")) < Decimal("1e-8")
    finally:
        session.close()


def test_ledger_blocks_new_risk_on_discrepancy_or_staleness(tmp_path, monkeypatch):
    session = _migrated_session(tmp_path, monkeypatch)
    try:
        account_id = _seed_account(session, environment="testnet")
        svc = AuthoritativeLedgerService()
        scope = svc.ensure_scope(session, broker_account_id=account_id, base_asset="USDT")

        t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
        t1 = t0 + timedelta(minutes=10)
        t2 = t0 + timedelta(minutes=20)

        m_open, _ = svc.ingest_balance_snapshot(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            endpoint="/api/v3/account",
            balances=[BalanceObservation("USDT", Decimal("1000"), Decimal("0"))],
            as_of_utc=t1,
            coverage_start_utc=t0,
            coverage_end_utc=t1,
            source_cursor="c1",
        )
        # Discrepancy: closing says 900 without any recorded fill/withdrawal.
        m_close, _ = svc.ingest_balance_snapshot(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            endpoint="/api/v3/account",
            balances=[BalanceObservation("USDT", Decimal("900"), Decimal("0"))],
            as_of_utc=t2,
            coverage_start_utc=t1,
            coverage_end_utc=t2,
            source_cursor="c2",
        )
        session.commit()

        verdict = svc.reconcile_period(
            session,
            scope_id=scope.id,
            evidence_class="testnet",
            opening_manifest_id=m_open.manifest_id,
            closing_manifest_id=m_close.manifest_id,
            now_utc=t2 + timedelta(seconds=30),
        )
        assert verdict.balanced is False
        assert verdict.blocks_new_risk is True
        assert verdict.status == "attention"
        assert verdict.discrepancies["USDT"] == Decimal("-100")

        gate = evaluate_authoritative_ledger_gate(verdict, expected_evidence_class="testnet")
        assert gate["allowed"] is False

        # Missing evidence also fails closed.
        missing_gate = evaluate_authoritative_ledger_gate(None, expected_evidence_class="testnet")
        assert missing_gate["allowed"] is False
        assert missing_gate["reason"] == "missing_authoritative_ledger_evidence"
    finally:
        session.close()

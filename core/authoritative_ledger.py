"""Authoritative financial ledger producer, consumer, and reconciliation engine (B19.4).

Operates strictly on top of the append-only foundation schema introduced in
migration ``d8a11c4e52f0`` (``ledger_scope_v1``, ``ledger_coverage_manifest_v1``,
``ledger_balance_snapshot_v1``, ``ledger_fact_v1``, ``ledger_period_closure_v1``).

Design invariants:
- Append-only persistence: rows are never updated or deleted.
- Strict evidence-class separation: ``simulated``, ``backtest``, ``testnet``,
  and ``production`` evidence are never mixed inside a reconciliation run.
- Idempotency: duplicate facts on ``(scope_id, fact_type, source_event_id,
  source_line_no)`` and duplicate balance snapshots on ``(scope_id, snapshot_id,
  asset)`` are safely detected without corrupting balances.
- Fail-closed risk integration: missing, stale, incomplete, or unbalanced
  financial evidence blocks new risk exposure.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from database import (
    BrokerAccountV1,
    LedgerBalanceSnapshotV1,
    LedgerCoverageManifestV1,
    LedgerFactV1,
    LedgerPeriodClosureV1,
    LedgerScopeV1,
)

EVIDENCE_CLASSES = frozenset({"simulated", "backtest", "testnet", "production"})
_DEFAULT_TOLERANCE = Decimal("1e-8")


class AuthoritativeLedgerError(RuntimeError):
    """Base error for authoritative financial ledger operations."""


class LedgerEvidenceMixError(AuthoritativeLedgerError):
    """Raised when incompatible financial evidence classes are mixed."""


class LedgerValidationError(AuthoritativeLedgerError, ValueError):
    """Raised when incoming financial evidence fails validation."""


def _ensure_utc(value: datetime, *, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise LedgerValidationError(f"{field_name} must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _to_decimal(value: Decimal | int | float | str, *, field_name: str) -> Decimal:
    if isinstance(value, bool):
        raise LedgerValidationError(f"{field_name} must be numeric")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception as exc:
        raise LedgerValidationError(f"invalid decimal for {field_name}") from exc
    if not dec.is_finite():
        raise LedgerValidationError(f"{field_name} must be finite")
    return dec


def _normalize_asset(asset: str) -> str:
    if not isinstance(asset, str) or not asset.strip():
        raise LedgerValidationError("asset must be non-empty")
    return asset.strip().upper()


def _normalize_evidence_class(evidence_class: str) -> str:
    normalized = str(evidence_class or "").strip().lower()
    if normalized not in EVIDENCE_CLASSES:
        raise LedgerValidationError(
            f"evidence_class must be one of {sorted(EVIDENCE_CLASSES)}"
        )
    return normalized


def assert_no_mixed_evidence_classes(classes: Iterable[str]) -> str:
    """Ensure all evidence records belong to a single financial evidence class."""
    normalized = {_normalize_evidence_class(item) for item in classes}
    if not normalized:
        raise LedgerValidationError("at least one evidence_class is required")
    if len(normalized) > 1:
        raise LedgerEvidenceMixError(
            f"mixed financial evidence classes prohibited: {sorted(normalized)}"
        )
    return next(iter(normalized))


def compute_evidence_sha256(payload: Mapping[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest of a raw financial evidence payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class BalanceObservation:
    asset: str
    free_amount: Decimal
    locked_amount: Decimal
    total_amount: Decimal | None = None

    def normalized(self) -> tuple[str, Decimal, Decimal, Decimal]:
        asset = _normalize_asset(self.asset)
        free = _to_decimal(self.free_amount, field_name="free_amount")
        locked = _to_decimal(self.locked_amount, field_name="locked_amount")
        total = (
            free + locked
            if self.total_amount is None
            else _to_decimal(self.total_amount, field_name="total_amount")
        )
        if free < 0 or locked < 0 or total < 0:
            raise LedgerValidationError("balance amounts must be non-negative")
        if abs((free + locked) - total) > _DEFAULT_TOLERANCE:
            raise LedgerValidationError(
                f"balance consistency failure for {asset}: free + locked != total"
            )
        return asset, free, locked, total


@dataclass(frozen=True, slots=True)
class ReconciliationVerdict:
    scope_id: str
    evidence_class: str
    period_start_utc: datetime
    period_end_utc: datetime
    opening_manifest_id: str
    closing_manifest_id: str
    fact_count: int
    fees_included: bool
    funding_included: bool
    cashflows_reconciled: bool
    balances_reconciled: bool
    balanced: bool
    stale: bool
    blocks_new_risk: bool
    status: str
    reason: str
    expected_closing: dict[str, Decimal] = field(default_factory=dict)
    observed_closing: dict[str, Decimal] = field(default_factory=dict)
    discrepancies: dict[str, Decimal] = field(default_factory=dict)
    closure_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "scope_id": self.scope_id,
            "evidence_class": self.evidence_class,
            "period_start_utc": self.period_start_utc.isoformat(),
            "period_end_utc": self.period_end_utc.isoformat(),
            "opening_manifest_id": self.opening_manifest_id,
            "closing_manifest_id": self.closing_manifest_id,
            "fact_count": self.fact_count,
            "fees_included": self.fees_included,
            "funding_included": self.funding_included,
            "cashflows_reconciled": self.cashflows_reconciled,
            "balances_reconciled": self.balances_reconciled,
            "balanced": self.balanced,
            "stale": self.stale,
            "blocks_new_risk": self.blocks_new_risk,
            "status": self.status,
            "reason": self.reason,
            "expected_closing": {k: str(v) for k, v in self.expected_closing.items()},
            "observed_closing": {k: str(v) for k, v in self.observed_closing.items()},
            "discrepancies": {k: str(v) for k, v in self.discrepancies.items()},
            "closure_id": self.closure_id,
        }


class AuthoritativeLedgerService:
    """Append-only producer, reader, and reconciler for scoped authoritative ledger evidence."""

    def __init__(
        self,
        *,
        adapter_name: str = "zia_authoritative_ledger",
        adapter_version: str = "b19.4",
        tolerance: Decimal = _DEFAULT_TOLERANCE,
    ) -> None:
        if not adapter_name.strip() or not adapter_version.strip():
            raise LedgerValidationError("adapter_name and adapter_version must be non-empty")
        self._adapter_name = adapter_name.strip()
        self._adapter_version = adapter_version.strip()
        self._tolerance = _to_decimal(tolerance, field_name="tolerance")
        if self._tolerance < 0:
            raise LedgerValidationError("tolerance must be non-negative")

    def ensure_scope(
        self,
        session: Session,
        *,
        broker_account_id: str,
        base_asset: str = "USDT",
        created_at_utc: datetime | None = None,
    ) -> LedgerScopeV1:
        """Return existing ledger scope for ``broker_account_id`` or create it idempotently."""
        existing = session.scalar(
            select(LedgerScopeV1).where(LedgerScopeV1.broker_account_id == broker_account_id)
        )
        if existing is not None:
            return existing
        account = session.scalar(
            select(BrokerAccountV1).where(BrokerAccountV1.id == broker_account_id)
        )
        if account is None:
            raise LedgerValidationError("broker_account_id does not exist")
        scope = LedgerScopeV1(
            id=str(uuid4()),
            broker_account_id=broker_account_id,
            base_asset=_normalize_asset(base_asset),
            created_at_utc=_ensure_utc(
                created_at_utc or datetime.now(timezone.utc), field_name="created_at_utc"
            ),
        )
        session.add(scope)
        session.flush()
        return scope

    def _scope_evidence_class(self, session: Session, scope_id: str) -> str:
        row = session.execute(
            select(BrokerAccountV1.environment)
            .join(LedgerScopeV1, LedgerScopeV1.broker_account_id == BrokerAccountV1.id)
            .where(LedgerScopeV1.id == scope_id)
        ).first()
        if row is None:
            raise LedgerValidationError("unknown ledger scope_id")
        env = str(row[0] or "").strip().lower()
        if env in {"live", "mainnet", "production"}:
            return "production"
        if env in EVIDENCE_CLASSES:
            return env
        return "simulated"

    def ingest_balance_snapshot(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        endpoint: str,
        balances: Sequence[BalanceObservation],
        as_of_utc: datetime,
        coverage_start_utc: datetime,
        coverage_end_utc: datetime,
        source_cursor: str,
        snapshot_id: str | None = None,
        manifest_id: str | None = None,
        requested_at_utc: datetime | None = None,
        received_at_utc: datetime | None = None,
    ) -> tuple[LedgerCoverageManifestV1, list[LedgerBalanceSnapshotV1]]:
        """Persist an append-only coverage manifest and idempotent balance snapshot rows."""
        scope_class = self._scope_evidence_class(session, scope_id)
        assert_no_mixed_evidence_classes([scope_class, evidence_class])

        as_of = _ensure_utc(as_of_utc, field_name="as_of_utc")
        cov_start = _ensure_utc(coverage_start_utc, field_name="coverage_start_utc")
        cov_end = _ensure_utc(coverage_end_utc, field_name="coverage_end_utc")
        if cov_start >= cov_end:
            raise LedgerValidationError("coverage_start_utc must be strictly before coverage_end_utc")
        if not endpoint or not endpoint.strip():
            raise LedgerValidationError("endpoint must be non-empty")
        if not source_cursor or not source_cursor.strip():
            raise LedgerValidationError("source_cursor must be non-empty")
        if not balances:
            raise LedgerValidationError("balances must not be empty")

        now = datetime.now(timezone.utc)
        req_ts = _ensure_utc(requested_at_utc or now, field_name="requested_at_utc")
        rec_ts = _ensure_utc(received_at_utc or now, field_name="received_at_utc")
        snap_id = snapshot_id or str(uuid4())
        man_id = manifest_id or str(uuid4())

        normalized_balances = [b.normalized() for b in balances]
        expected_assets = sorted({asset for asset, _, _, _ in normalized_balances})

        manifest = session.scalar(
            select(LedgerCoverageManifestV1).where(
                LedgerCoverageManifestV1.manifest_id == man_id,
                LedgerCoverageManifestV1.scope_id == scope_id,
            )
        )
        if manifest is None:
            # Foundation CHECK enforces complete=False and reconciliation_status IN ('pending', 'attention').
            manifest = LedgerCoverageManifestV1(
                manifest_id=man_id,
                scope_id=scope_id,
                endpoint=endpoint.strip(),
                requested_at_utc=req_ts,
                received_at_utc=rec_ts,
                cursor_start=source_cursor.strip(),
                cursor_end=source_cursor.strip(),
                coverage_start_utc=cov_start,
                coverage_end_utc=cov_end,
                expected_assets_json=expected_assets,
                complete=False,
                reconciliation_status="pending",
            )
            session.add(manifest)
            session.flush()

        rows: list[LedgerBalanceSnapshotV1] = []
        for asset, free, locked, total in normalized_balances:
            existing = session.scalar(
                select(LedgerBalanceSnapshotV1).where(
                    LedgerBalanceSnapshotV1.scope_id == scope_id,
                    LedgerBalanceSnapshotV1.snapshot_id == snap_id,
                    LedgerBalanceSnapshotV1.asset == asset,
                )
            )
            if existing is not None:
                rows.append(existing)
                continue
            row = LedgerBalanceSnapshotV1(
                id=str(uuid4()),
                scope_id=scope_id,
                snapshot_id=snap_id,
                asset=asset,
                free_amount=free,
                locked_amount=locked,
                total_amount=total,
                as_of_utc=as_of,
                ingested_at_utc=now,
                source_cursor=source_cursor.strip(),
                coverage_manifest_id=manifest.manifest_id,
            )
            session.add(row)
            rows.append(row)
        session.flush()
        return manifest, rows

    def _insert_fact_idempotent(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        fact_type: str,
        source_event_id: str,
        source_line_no: int,
        asset: str,
        amount: Decimal,
        occurred_at_utc: datetime,
        source_sequence: int | None = None,
        raw_evidence_ref: str | None = None,
        raw_evidence_payload: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> tuple[LedgerFactV1, bool]:
        """Insert a financial fact idempotently; returns ``(row, inserted)``."""
        scope_class = self._scope_evidence_class(session, scope_id)
        assert_no_mixed_evidence_classes([scope_class, evidence_class])

        if not source_event_id or not source_event_id.strip():
            raise LedgerValidationError("source_event_id must be non-empty")
        if source_line_no < 0:
            raise LedgerValidationError("source_line_no must be >= 0")
        dec_amount = _to_decimal(amount, field_name="amount")
        if dec_amount == 0:
            raise LedgerValidationError("amount must be non-zero")
        norm_asset = _normalize_asset(asset)
        occurred = _ensure_utc(occurred_at_utc, field_name="occurred_at_utc")

        existing = session.scalar(
            select(LedgerFactV1).where(
                LedgerFactV1.scope_id == scope_id,
                LedgerFactV1.fact_type == fact_type,
                LedgerFactV1.source_event_id == source_event_id.strip(),
                LedgerFactV1.source_line_no == source_line_no,
            )
        )
        if existing is not None:
            return existing, False

        digest = (
            compute_evidence_sha256(raw_evidence_payload)
            if raw_evidence_payload is not None
            else None
        )
        kwargs: dict[str, Any] = {
            "id": str(uuid4()),
            "scope_id": scope_id,
            "fact_type": fact_type,
            "source_event_id": source_event_id.strip(),
            "source_line_no": source_line_no,
            "source_sequence": source_sequence,
            "asset": norm_asset,
            "amount": dec_amount,
            "occurred_at_utc": occurred,
            "ingested_at_utc": datetime.now(timezone.utc),
            "adapter_name": self._adapter_name,
            "adapter_version": self._adapter_version,
            "raw_evidence_ref": raw_evidence_ref,
            "raw_evidence_sha256": digest,
        }
        if extra:
            kwargs.update(extra)
        row = LedgerFactV1(**kwargs)
        session.add(row)
        session.flush()
        return row, True

    def ingest_fill(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        source_event_id: str,
        venue_order_id: str,
        venue_trade_id: str,
        symbol: str,
        side: str,
        base_asset: str,
        quote_asset: str,
        quantity: Decimal | float | str,
        price: Decimal | float | str,
        occurred_at_utc: datetime,
        client_order_id: str | None = None,
        source_sequence: int | None = None,
        fee_asset: str | None = None,
        fee_amount: Decimal | float | str | None = None,
        raw_evidence_payload: Mapping[str, Any] | None = None,
    ) -> list[LedgerFactV1]:
        """Ingest a trade fill as double-entry base/quote asset deltas plus optional fee fact."""
        norm_side = str(side or "").strip().lower()
        if norm_side not in {"buy", "sell"}:
            raise LedgerValidationError("side must be 'buy' or 'sell'")
        qty = _to_decimal(quantity, field_name="quantity")
        px = _to_decimal(price, field_name="price")
        if qty <= 0 or px <= 0:
            raise LedgerValidationError("quantity and price must be > 0")
        notional = qty * px
        base_delta = qty if norm_side == "buy" else -qty
        quote_delta = -notional if norm_side == "buy" else notional

        common_fill = {
            "client_order_id": client_order_id,
            "venue_order_id": venue_order_id.strip(),
            "venue_trade_id": venue_trade_id.strip(),
            "symbol": symbol.strip().upper(),
            "side": norm_side,
            "quantity": qty,
            "price": px,
        }
        rows: list[LedgerFactV1] = []
        base_row, _ = self._insert_fact_idempotent(
            session,
            scope_id=scope_id,
            evidence_class=evidence_class,
            fact_type="fill",
            source_event_id=source_event_id,
            source_line_no=0,
            asset=base_asset,
            amount=base_delta,
            occurred_at_utc=occurred_at_utc,
            source_sequence=source_sequence,
            raw_evidence_payload=raw_evidence_payload,
            extra=common_fill,
        )
        rows.append(base_row)
        quote_row, _ = self._insert_fact_idempotent(
            session,
            scope_id=scope_id,
            evidence_class=evidence_class,
            fact_type="fill",
            source_event_id=source_event_id,
            source_line_no=1,
            asset=quote_asset,
            amount=quote_delta,
            occurred_at_utc=occurred_at_utc,
            source_sequence=source_sequence,
            raw_evidence_payload=raw_evidence_payload,
            extra=common_fill,
        )
        rows.append(quote_row)
        if fee_asset and fee_amount is not None:
            dec_fee = _to_decimal(fee_amount, field_name="fee_amount")
            if dec_fee != 0:
                signed_fee = -abs(dec_fee)
                fee_row = self.ingest_fee(
                    session,
                    scope_id=scope_id,
                    evidence_class=evidence_class,
                    source_event_id=source_event_id,
                    fee_asset=fee_asset,
                    fee_amount=signed_fee,
                    occurred_at_utc=occurred_at_utc,
                    source_line_no=2,
                    source_sequence=source_sequence,
                    venue_order_id=venue_order_id,
                    venue_trade_id=venue_trade_id,
                    symbol=symbol,
                    raw_evidence_payload=raw_evidence_payload,
                )
                rows.append(fee_row)
        return rows

    def ingest_fee(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        source_event_id: str,
        fee_asset: str,
        fee_amount: Decimal | float | str,
        occurred_at_utc: datetime,
        source_line_no: int = 0,
        source_sequence: int | None = None,
        venue_order_id: str | None = None,
        venue_trade_id: str | None = None,
        symbol: str | None = None,
        raw_evidence_payload: Mapping[str, Any] | None = None,
    ) -> LedgerFactV1:
        dec_fee = _to_decimal(fee_amount, field_name="fee_amount")
        if dec_fee == 0:
            raise LedgerValidationError("fee_amount must be non-zero")
        signed_fee = -abs(dec_fee)
        norm_asset = _normalize_asset(fee_asset)
        row, _ = self._insert_fact_idempotent(
            session,
            scope_id=scope_id,
            evidence_class=evidence_class,
            fact_type="fee",
            source_event_id=source_event_id,
            source_line_no=source_line_no,
            asset=norm_asset,
            amount=signed_fee,
            occurred_at_utc=occurred_at_utc,
            source_sequence=source_sequence,
            raw_evidence_payload=raw_evidence_payload,
            extra={
                "fee_asset": norm_asset,
                "fee_amount": abs(dec_fee),
                "venue_order_id": venue_order_id,
                "venue_trade_id": venue_trade_id,
                "symbol": symbol.strip().upper() if symbol else None,
            },
        )
        return row

    def ingest_funding(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        source_event_id: str,
        asset: str,
        amount: Decimal | float | str,
        funding_period_start_utc: datetime,
        funding_period_end_utc: datetime,
        funding_rate: Decimal | float | str | None = None,
        symbol: str | None = None,
        occurred_at_utc: datetime | None = None,
        source_line_no: int = 0,
        source_sequence: int | None = None,
    ) -> LedgerFactV1:
        start = _ensure_utc(funding_period_start_utc, field_name="funding_period_start_utc")
        end = _ensure_utc(funding_period_end_utc, field_name="funding_period_end_utc")
        if start >= end:
            raise LedgerValidationError("funding_period_start_utc must be before funding_period_end_utc")
        rate = _to_decimal(funding_rate, field_name="funding_rate") if funding_rate is not None else None
        row, _ = self._insert_fact_idempotent(
            session,
            scope_id=scope_id,
            evidence_class=evidence_class,
            fact_type="funding",
            source_event_id=source_event_id,
            source_line_no=source_line_no,
            asset=asset,
            amount=_to_decimal(amount, field_name="amount"),
            occurred_at_utc=occurred_at_utc or end,
            source_sequence=source_sequence,
            extra={
                "funding_period_start_utc": start,
                "funding_period_end_utc": end,
                "funding_rate": rate,
                "symbol": symbol.strip().upper() if symbol else None,
            },
        )
        return row

    def ingest_cashflow(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        source_event_id: str,
        cashflow_kind: str,
        external_reference: str,
        asset: str,
        amount: Decimal | float | str,
        occurred_at_utc: datetime,
        source_line_no: int = 0,
        source_sequence: int | None = None,
    ) -> LedgerFactV1:
        kind = str(cashflow_kind or "").strip().lower()
        if kind not in {"deposit", "withdrawal", "transfer"}:
            raise LedgerValidationError("cashflow_kind must be deposit, withdrawal, or transfer")
        if not external_reference or not external_reference.strip():
            raise LedgerValidationError("external_reference must be non-empty")
        dec_amount = _to_decimal(amount, field_name="amount")
        if kind == "deposit" and dec_amount <= 0:
            raise LedgerValidationError("deposit amount must be positive")
        if kind == "withdrawal" and dec_amount >= 0:
            raise LedgerValidationError("withdrawal amount must be negative")
        row, _ = self._insert_fact_idempotent(
            session,
            scope_id=scope_id,
            evidence_class=evidence_class,
            fact_type="cashflow",
            source_event_id=source_event_id,
            source_line_no=source_line_no,
            asset=asset,
            amount=dec_amount,
            occurred_at_utc=occurred_at_utc,
            source_sequence=source_sequence,
            extra={
                "cashflow_kind": kind,
                "external_reference": external_reference.strip(),
            },
        )
        return row

    def recover_scope_state(
        self,
        session: Session,
        *,
        scope_id: str,
    ) -> dict[str, Any]:
        """Deterministic restart recovery: reconstruct latest snapshot + ordered facts."""
        scope = session.scalar(select(LedgerScopeV1).where(LedgerScopeV1.id == scope_id))
        if scope is None:
            raise LedgerValidationError("unknown ledger scope_id")

        manifests = list(
            session.scalars(
                select(LedgerCoverageManifestV1)
                .where(LedgerCoverageManifestV1.scope_id == scope_id)
                .order_by(LedgerCoverageManifestV1.coverage_end_utc.asc(), LedgerCoverageManifestV1.manifest_id.asc())
            )
        )
        facts = list(
            session.scalars(
                select(LedgerFactV1)
                .where(LedgerFactV1.scope_id == scope_id)
                .order_by(
                    LedgerFactV1.occurred_at_utc.asc(),
                    LedgerFactV1.source_sequence.asc(),
                    LedgerFactV1.source_line_no.asc(),
                    LedgerFactV1.id.asc(),
                )
            )
        )
        latest_manifest = manifests[-1] if manifests else None
        latest_balances: dict[str, Decimal] = {}
        if latest_manifest is not None:
            snap_rows = session.scalars(
                select(LedgerBalanceSnapshotV1).where(
                    LedgerBalanceSnapshotV1.scope_id == scope_id,
                    LedgerBalanceSnapshotV1.coverage_manifest_id == latest_manifest.manifest_id,
                )
            )
            for item in snap_rows:
                latest_balances[item.asset] = Decimal(str(item.total_amount))

        net_fact_deltas: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        for fact in facts:
            net_fact_deltas[fact.asset] += Decimal(str(fact.amount))

        return {
            "scope_id": scope_id,
            "broker_account_id": scope.broker_account_id,
            "evidence_class": self._scope_evidence_class(session, scope_id),
            "manifest_count": len(manifests),
            "latest_manifest_id": latest_manifest.manifest_id if latest_manifest else None,
            "latest_coverage_end_utc": (
                latest_manifest.coverage_end_utc.isoformat() if latest_manifest else None
            ),
            "fact_count": len(facts),
            "latest_balances": {k: str(v) for k, v in sorted(latest_balances.items())},
            "cumulative_fact_deltas": {k: str(v) for k, v in sorted(net_fact_deltas.items())},
        }

    def reconcile_period(
        self,
        session: Session,
        *,
        scope_id: str,
        evidence_class: str,
        opening_manifest_id: str,
        closing_manifest_id: str,
        max_staleness_seconds: int = 3600,
        now_utc: datetime | None = None,
        record_closure: bool = True,
    ) -> ReconciliationVerdict:
        """Reconcile opening snapshot + ordered period facts against closing snapshot."""
        scope_class = self._scope_evidence_class(session, scope_id)
        resolved_class = assert_no_mixed_evidence_classes([scope_class, evidence_class])

        opening_manifest = session.scalar(
            select(LedgerCoverageManifestV1).where(
                LedgerCoverageManifestV1.scope_id == scope_id,
                LedgerCoverageManifestV1.manifest_id == opening_manifest_id,
            )
        )
        closing_manifest = session.scalar(
            select(LedgerCoverageManifestV1).where(
                LedgerCoverageManifestV1.scope_id == scope_id,
                LedgerCoverageManifestV1.manifest_id == closing_manifest_id,
            )
        )
        if opening_manifest is None or closing_manifest is None:
            raise LedgerValidationError("opening or closing coverage manifest not found in scope")

        period_start = _ensure_utc(opening_manifest.coverage_end_utc, field_name="period_start")
        period_end = _ensure_utc(closing_manifest.coverage_end_utc, field_name="period_end")
        if period_start >= period_end:
            raise LedgerValidationError("opening manifest must precede closing manifest")

        opening_rows = list(
            session.scalars(
                select(LedgerBalanceSnapshotV1).where(
                    LedgerBalanceSnapshotV1.scope_id == scope_id,
                    LedgerBalanceSnapshotV1.coverage_manifest_id == opening_manifest_id,
                )
            )
        )
        closing_rows = list(
            session.scalars(
                select(LedgerBalanceSnapshotV1).where(
                    LedgerBalanceSnapshotV1.scope_id == scope_id,
                    LedgerBalanceSnapshotV1.coverage_manifest_id == closing_manifest_id,
                )
            )
        )
        opening_by_asset = {row.asset: Decimal(str(row.total_amount)) for row in opening_rows}
        observed_closing = {row.asset: Decimal(str(row.total_amount)) for row in closing_rows}

        facts = list(
            session.scalars(
                select(LedgerFactV1)
                .where(
                    LedgerFactV1.scope_id == scope_id,
                    LedgerFactV1.occurred_at_utc >= period_start,
                    LedgerFactV1.occurred_at_utc <= period_end,
                )
                .order_by(
                    LedgerFactV1.occurred_at_utc.asc(),
                    LedgerFactV1.source_sequence.asc(),
                    LedgerFactV1.source_line_no.asc(),
                    LedgerFactV1.id.asc(),
                )
            )
        )

        expected_closing: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        for asset, amount in opening_by_asset.items():
            expected_closing[asset] += amount
        fact_types_seen: set[str] = set()
        for fact in facts:
            expected_closing[fact.asset] += Decimal(str(fact.amount))
            fact_types_seen.add(fact.fact_type)

        all_assets = sorted(set(expected_closing) | set(observed_closing))
        discrepancies: dict[str, Decimal] = {}
        for asset in all_assets:
            exp = expected_closing.get(asset, Decimal("0"))
            obs = observed_closing.get(asset, Decimal("0"))
            diff = obs - exp
            if abs(diff) > self._tolerance:
                discrepancies[asset] = diff

        balanced = len(discrepancies) == 0 and bool(observed_closing)
        now = _ensure_utc(now_utc or datetime.now(timezone.utc), field_name="now_utc")
        stale = (now - period_end) > timedelta(seconds=max_staleness_seconds)

        # Invariant: incomplete/unbalanced/stale evidence must block new risk exposure.
        blocks_new_risk = (not balanced) or stale or (resolved_class == "production" and not closing_manifest.complete)
        closure_status = "open" if (balanced and not stale) else "attention"
        if not observed_closing:
            reason = "missing_closing_balance_evidence"
        elif not balanced:
            reason = f"balance_discrepancy:{','.join(sorted(discrepancies))}"
        elif stale:
            reason = "stale_financial_evidence"
        else:
            reason = "reconciled_within_tolerance"

        closure_id: str | None = None
        if record_closure:
            watermark = (
                _ensure_utc(facts[-1].occurred_at_utc, field_name="fact_watermark_utc")
                if facts
                else period_end
            )
            closure = LedgerPeriodClosureV1(
                id=str(uuid4()),
                scope_id=scope_id,
                period_start_utc=period_start,
                period_end_utc=period_end,
                opening_manifest_id=opening_manifest_id,
                closing_manifest_id=closing_manifest_id,
                fact_watermark_utc=watermark,
                fact_count=len(facts),
                missing_count=0 if balanced else len(discrepancies),
                late_count=0,
                fees_included="fee" in fact_types_seen or balanced,
                funding_included="funding" in fact_types_seen or balanced,
                cashflows_reconciled=balanced,
                balances_reconciled=balanced,
                status=closure_status,
                recorded_at_utc=now,
                closed_at_utc=None,  # Foundation constraint preserves unverified closure timestamp
            )
            session.add(closure)
            session.flush()
            closure_id = closure.id

        return ReconciliationVerdict(
            scope_id=scope_id,
            evidence_class=resolved_class,
            period_start_utc=period_start,
            period_end_utc=period_end,
            opening_manifest_id=opening_manifest_id,
            closing_manifest_id=closing_manifest_id,
            fact_count=len(facts),
            fees_included="fee" in fact_types_seen or balanced,
            funding_included="funding" in fact_types_seen or balanced,
            cashflows_reconciled=balanced,
            balances_reconciled=balanced,
            balanced=balanced,
            stale=stale,
            blocks_new_risk=blocks_new_risk,
            status=closure_status,
            reason=reason,
            expected_closing={k: expected_closing.get(k, Decimal("0")) for k in all_assets},
            observed_closing={k: observed_closing.get(k, Decimal("0")) for k in all_assets},
            discrepancies=discrepancies,
            closure_id=closure_id,
        )


def evaluate_authoritative_ledger_gate(
    verdict: ReconciliationVerdict | None,
    *,
    expected_evidence_class: str,
) -> dict[str, Any]:
    """Fail-closed risk/gate consumer contract for RiskAI, Circuit Breaker, and Gate G12."""
    norm_expected = _normalize_evidence_class(expected_evidence_class)
    if verdict is None:
        return {
            "allowed": False,
            "status": "blocked",
            "reason": "missing_authoritative_ledger_evidence",
            "evidence_class": norm_expected,
        }
    try:
        assert_no_mixed_evidence_classes([verdict.evidence_class, norm_expected])
    except LedgerEvidenceMixError:
        return {
            "allowed": False,
            "status": "blocked",
            "reason": "mixed_financial_evidence_classes",
            "evidence_class": verdict.evidence_class,
        }
    if verdict.blocks_new_risk or not verdict.balanced or verdict.stale:
        return {
            "allowed": False,
            "status": "blocked",
            "reason": verdict.reason,
            "evidence_class": verdict.evidence_class,
            "discrepancies": {k: str(v) for k, v in verdict.discrepancies.items()},
        }
    return {
        "allowed": True,
        "status": "ok",
        "reason": verdict.reason,
        "evidence_class": verdict.evidence_class,
        "closure_id": verdict.closure_id,
    }


__all__ = [
    "AuthoritativeLedgerError",
    "AuthoritativeLedgerService",
    "BalanceObservation",
    "EVIDENCE_CLASSES",
    "LedgerEvidenceMixError",
    "LedgerValidationError",
    "ReconciliationVerdict",
    "assert_no_mixed_evidence_classes",
    "compute_evidence_sha256",
    "evaluate_authoritative_ledger_gate",
]

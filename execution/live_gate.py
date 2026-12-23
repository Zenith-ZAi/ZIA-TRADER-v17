"""Per-user live gate (B4).

Live submission requires *all* of the following, evaluated at the call boundary:

1. the legacy global flags (`LIVE_KILL_SWITCH` off, `LIVE_TRADING_ENABLED` and
   `LIVE_MODE` on) via `live_submission_block_reason`;
2. `EXCHANGE_LIVE_CONNECTION_ENABLED` and `LIVE_RISK_CONFIG_APPROVED`;
3. no global emergency disable (`execution_control_v1` scope `global`);
4. no per-user emergency disable (`scope_key = user:<id>`);
5. an approved, unexpired, unrevoked `live_authorization_v1` row for the user.

Any missing input fails closed with a machine-readable reason. The gate never
returns secrets and never enables execution by itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from database import ExecutionControlV1, LiveAuthorizationV1, utc_now
from execution.live_authorization import live_submission_block_reason
from security.identity import AuthenticatedUser, Conflict, NotFound

_DEFAULT_AUTH_TTL = timedelta(days=30)


@dataclass(frozen=True)
class LiveGateDecision:
    allowed: bool
    code: str
    reasons: tuple[str, ...] = ()
    authorization_status: str | None = None
    expires_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "reasons": list(self.reasons),
            "authorization_status": self.authorization_status,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }


@dataclass(frozen=True)
class LiveAuthorizationView:
    user_id: str
    status: str
    reason: str | None = None
    requested_at: datetime | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "status": self.status,
            "reason": self.reason,
            "requested_at": self.requested_at.isoformat() if self.requested_at else None,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at.isoformat() if self.approved_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
        }


def _is_admin(actor: AuthenticatedUser) -> bool:
    return "admin" in set(actor.roles or ())


class LiveGate:
    """DB-backed live authorization and emergency controls."""

    def __init__(
        self,
        settings: Any,
        session_factory: Callable[[], Session],
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._now = now

    # ------------------------------------------------------------ helpers
    def _control(self, session: Session, scope_key: str) -> ExecutionControlV1 | None:
        return session.execute(
            select(ExecutionControlV1).where(ExecutionControlV1.scope_key == scope_key)
        ).scalar_one_or_none()

    @staticmethod
    def _authorization(session: Session, user_id: str) -> LiveAuthorizationV1 | None:
        return session.execute(
            select(LiveAuthorizationV1).where(LiveAuthorizationV1.user_id == str(user_id))
        ).scalar_one_or_none()

    def _global_flags_reason(self) -> str | None:
        reason = live_submission_block_reason(self._settings)
        if reason:
            return reason
        if not bool(getattr(self._settings, "EXCHANGE_LIVE_CONNECTION_ENABLED", False)):
            return "EXCHANGE_LIVE_CONNECTION_ENABLED desabilitado"
        if not bool(getattr(self._settings, "LIVE_RISK_CONFIG_APPROVED", False)):
            return "LIVE_RISK_CONFIG_APPROVED não aprovado"
        if bool(getattr(self._settings, "EXECUTION_EMERGENCY_DISABLE", False)):
            return "EXECUTION_EMERGENCY_DISABLE ativo"
        return None

    def emergency_disabled(self, user_id: str | None = None) -> bool:
        with self._session_factory() as session:
            with session.begin():
                global_row = self._control(session, "global")
                if global_row is not None and bool(global_row.emergency_disabled):
                    return True
                if user_id:
                    row = self._control(session, f"user:{user_id}")
                    if row is not None and bool(row.emergency_disabled):
                        return True
        return False

    # ----------------------------------------------------------- decision
    def evaluate(self, user_id: str, *, environment: str = "live") -> LiveGateDecision:
        reasons: list[str] = []
        if str(environment or "").strip().lower() != "live":
            return LiveGateDecision(
                allowed=False, code="not_live_environment", reasons=("ambiente não é live",)
            )
        flag_reason = self._global_flags_reason()
        if flag_reason:
            reasons.append(flag_reason)
        now = self._now()
        status: str | None = None
        expires_at: datetime | None = None
        with self._session_factory() as session:
            with session.begin():
                global_row = self._control(session, "global")
                if global_row is not None and bool(global_row.emergency_disabled):
                    reasons.append("desligamento emergencial global ativo")
                user_row = self._control(session, f"user:{user_id}")
                if user_row is not None and bool(user_row.emergency_disabled):
                    reasons.append("desligamento emergencial do usuário ativo")
                auth = self._authorization(session, user_id)
                if auth is None:
                    reasons.append("autorização live ausente")
                else:
                    status = str(auth.status)
                    expires_at = auth.expires_at
                    if status != "approved":
                        reasons.append(f"autorização live com status {status}")
                    elif auth.revoked_at is not None:
                        reasons.append("autorização live revogada")
                    elif auth.expires_at is not None and auth.expires_at <= now:
                        reasons.append("autorização live expirada")
        if reasons:
            return LiveGateDecision(
                allowed=False,
                code="live_blocked",
                reasons=tuple(reasons),
                authorization_status=status,
                expires_at=expires_at,
            )
        return LiveGateDecision(
            allowed=True,
            code="live_allowed",
            reasons=(),
            authorization_status=status,
            expires_at=expires_at,
        )

    def require_live(self, user_id: str, *, environment: str = "live") -> None:
        decision = self.evaluate(user_id, environment=environment)
        if not decision.allowed:
            raise LiveGateBlocked(decision)

    # ------------------------------------------------------ authorization
    def request_authorization(
        self, actor: AuthenticatedUser, *, reason: str | None = None
    ) -> LiveAuthorizationView:
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = self._authorization(session, actor.user_id)
                if row is not None and str(row.status) in {"pending", "approved"}:
                    raise Conflict("já existe pedido/autorização live para o usuário")
                if row is None:
                    row = LiveAuthorizationV1(
                        user_id=str(actor.user_id),
                        status="pending",
                        reason=(reason or "")[:255] or None,
                        requested_at=now,
                    )
                    session.add(row)
                else:
                    row.status = "pending"
                    row.reason = (reason or "")[:255] or None
                    row.requested_at = now
                    row.approved_by = None
                    row.approved_at = None
                    row.revoked_at = None
                    row.expires_at = None
                session.flush()
                return self._view(row)

    def approve(
        self,
        actor: AuthenticatedUser,
        user_id: str,
        *,
        expires_in_days: int = 30,
        reason: str | None = None,
    ) -> LiveAuthorizationView:
        if not _is_admin(actor):
            raise LiveGateForbidden("somente admin aprova autorização live")
        days = int(expires_in_days)
        if days < 1 or days > 365:
            raise LiveGateForbidden("validade deve ficar entre 1 e 365 dias")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = self._authorization(session, user_id)
                if row is None:
                    row = LiveAuthorizationV1(
                        user_id=str(user_id),
                        status="pending",
                        requested_at=now,
                    )
                    session.add(row)
                row.status = "approved"
                row.approved_by = str(actor.user_id)
                row.approved_at = now
                row.expires_at = now + timedelta(days=days)
                row.revoked_at = None
                if reason:
                    row.reason = reason[:255]
                session.flush()
                return self._view(row)

    def revoke(self, actor: AuthenticatedUser, user_id: str) -> LiveAuthorizationView:
        if not _is_admin(actor):
            raise LiveGateForbidden("somente admin revoga autorização live")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = self._authorization(session, user_id)
                if row is None:
                    raise NotFound("autorização live inexistente")
                row.status = "revoked"
                row.revoked_at = now
                session.flush()
                return self._view(row)

    def get_authorization(self, actor: AuthenticatedUser) -> LiveAuthorizationView | None:
        with self._session_factory() as session:
            with session.begin():
                row = self._authorization(session, actor.user_id)
                return self._view(row) if row is not None else None

    # ------------------------------------------------------- emergency
    def set_emergency_disable(
        self,
        actor: AuthenticatedUser,
        *,
        disabled: bool,
        user_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if not _is_admin(actor):
            raise LiveGateForbidden("somente admin altera desligamento emergencial")
        scope = "global" if not user_id else f"user:{user_id}"
        if not user_id and not disabled:
            raise LiveGateForbidden("reabilitação global exige reinício controlado, não API")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = self._control(session, scope)
                if row is None:
                    row = ExecutionControlV1(
                        scope_key=scope,
                        user_id=None if not user_id else str(user_id),
                        emergency_disabled=bool(disabled),
                        reason=(reason or "")[:255] or None,
                        updated_by=str(actor.user_id),
                        updated_at=now,
                    )
                    session.add(row)
                else:
                    row.emergency_disabled = bool(disabled)
                    row.reason = (reason or "")[:255] or None
                    row.updated_by = str(actor.user_id)
                    row.updated_at = now
                session.flush()
                return {
                    "scope_key": row.scope_key,
                    "emergency_disabled": bool(row.emergency_disabled),
                    "reason": row.reason,
                    "updated_by": row.updated_by,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                }

    def emergency_status(self) -> dict[str, Any]:
        with self._session_factory() as session:
            with session.begin():
                rows = session.execute(select(ExecutionControlV1)).scalars().all()
                return {
                    "global": next(
                        (bool(r.emergency_disabled) for r in rows if r.scope_key == "global"),
                        False,
                    ),
                    "entries": [
                        {
                            "scope_key": r.scope_key,
                            "emergency_disabled": bool(r.emergency_disabled),
                            "reason": r.reason,
                            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                        }
                        for r in rows
                    ],
                }

    @staticmethod
    def _view(row: LiveAuthorizationV1) -> LiveAuthorizationView:
        return LiveAuthorizationView(
            user_id=row.user_id,
            status=row.status,
            reason=row.reason,
            requested_at=row.requested_at,
            approved_by=row.approved_by,
            approved_at=row.approved_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
        )

    def __repr__(self) -> str:  # pragma: no cover
        return "LiveGate(fail_closed=True)"


class LiveGateBlocked(RuntimeError):
    code = "live_blocked"
    status_code = 403

    def __init__(self, decision: LiveGateDecision) -> None:
        super().__init__("live bloqueado: " + "; ".join(decision.reasons))
        self.decision = decision


class LiveGateForbidden(RuntimeError):
    code = "live_forbidden"
    status_code = 403

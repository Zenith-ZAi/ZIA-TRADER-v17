"""Durable per-user live execution arm (B4-LIVE).

An approved `live_authorization_v1` says the user may trade live; the arm says
the backend is *currently* allowed to build the mainnet adapter for one specific
credential. The arm is a database row, so a process restart never re-arms live
execution: the safe state (no row / revoked / expired) is the default.

Arming requires `LIVE_RISK_CONFIG_APPROVED=true`; otherwise the call fails
closed. The maximum TTL is 24h so a forgotten arm expires on its own.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from database import LiveExecutionArmV1, utc_now

_MAX_TTL_SECONDS = 86_400


class LiveArmError(RuntimeError):
    code = "live_arm_error"
    status_code = 403


class LiveArmBlocked(LiveArmError):
    code = "live_arm_required"
    status_code = 403

    def __init__(self, reason: str) -> None:
        super().__init__(f"execução live desarmada: {reason}")


class LiveArmInvalid(LiveArmError):
    code = "live_arm_invalid"
    status_code = 400


@dataclass(frozen=True)
class LiveArmView:
    user_id: str
    credential_id: str
    environment: str
    armed_at: datetime
    expires_at: datetime
    armed_by: str
    reason: str | None = None
    revoked_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "credential_id": self.credential_id,
            "environment": self.environment,
            "armed_at": self.armed_at.isoformat() if self.armed_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "armed_by": self.armed_by,
            "reason": self.reason,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
        }


class LiveArmStore:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        settings: Any,
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._now = now

    def _row(self, session: Session, user_id: str) -> LiveExecutionArmV1 | None:
        return session.execute(
            select(LiveExecutionArmV1).where(LiveExecutionArmV1.user_id == str(user_id))
        ).scalar_one_or_none()

    def arm(
        self,
        user_id: str,
        credential_id: str,
        *,
        armed_by: str,
        ttl_seconds: int = 3600,
        reason: str | None = None,
    ) -> LiveArmView:
        if not bool(getattr(self._settings, "LIVE_RISK_CONFIG_APPROVED", False)):
            raise LiveArmError("LIVE_RISK_CONFIG_APPROVED precisa estar aprovado para armar live")
        owner = str(user_id or "").strip()
        credential = str(credential_id or "").strip()
        if not owner or not credential:
            raise LiveArmInvalid("user_id e credential_id são obrigatórios")
        ttl = int(ttl_seconds)
        if ttl < 1 or ttl > _MAX_TTL_SECONDS:
            raise LiveArmInvalid("ttl deve ficar entre 1 e 86400 segundos")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = self._row(session, owner)
                if row is None:
                    row = LiveExecutionArmV1(
                        user_id=owner,
                        credential_id=credential,
                        environment="live",
                        armed_at=now,
                        expires_at=now + timedelta(seconds=ttl),
                        armed_by=str(armed_by),
                        reason=(reason or "")[:255] or None,
                    )
                    session.add(row)
                else:
                    row.credential_id = credential
                    row.environment = "live"
                    row.armed_at = now
                    row.expires_at = now + timedelta(seconds=ttl)
                    row.armed_by = str(armed_by)
                    row.reason = (reason or "")[:255] or None
                    row.revoked_at = None
                session.flush()
                return self._view(row)

    def disarm(self, user_id: str, *, actor: str, reason: str | None = None) -> bool:
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = self._row(session, user_id)
                if row is None:
                    return False
                row.revoked_at = now
                row.reason = (reason or "")[:255] or row.reason
                row.armed_by = str(actor)
                session.flush()
                return True

    def require_armed(self, user_id: str, credential_id: str) -> LiveArmView:
        with self._session_factory() as session:
            with session.begin():
                row = self._row(session, user_id)
                if row is None:
                    raise LiveArmBlocked("usuário sem armadura")
                if row.revoked_at is not None:
                    raise LiveArmBlocked("armadura revogada")
                if row.expires_at is None or row.expires_at <= self._now():
                    raise LiveArmBlocked("armadura expirada")
                if str(row.credential_id) != str(credential_id):
                    raise LiveArmBlocked("armadura pertence a outra credencial")
                if str(row.environment) != "live":
                    raise LiveArmBlocked("armadura não é de ambiente live")
                return self._view(row)

    def status(self, user_id: str) -> LiveArmView | None:
        with self._session_factory() as session:
            with session.begin():
                row = self._row(session, user_id)
                return self._view(row) if row is not None else None

    @staticmethod
    def _view(row: LiveExecutionArmV1) -> LiveArmView:
        return LiveArmView(
            user_id=row.user_id,
            credential_id=row.credential_id,
            environment=row.environment,
            armed_at=row.armed_at,
            expires_at=row.expires_at,
            armed_by=row.armed_by,
            reason=row.reason,
            revoked_at=row.revoked_at,
        )

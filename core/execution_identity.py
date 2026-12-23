"""Execution identity and per-user connector factory (B4).

The identity is the only path from an authenticated request to an execution
connector. It binds:

- the authenticated `user_id`/session;
- the exchange credential id owned by that user;
- the credential environment (`testnet`/`demo`/`live`), which must match the
  environment requested by the call;
- for live, a positive `LiveGate.evaluate` decision, a durable arm row for that
  exact credential and an approved risk configuration (plus an optional
  `risk_guard` hook) at build time.

`testnet`/`demo` build a `BinanceSpotAdapter` with a *copy* of settings whose
`BINANCE_MODE`/`BINANCE_BASE_URL` point to the credential environment, so a
testnet credential can never reach the demo host and vice versa. Live builds a
`BinanceMainnetAdapter` with the credential decrypted from the vault; the
adapter keeps its own fail-closed checks (live flags, kill switch, shadow mode,
idempotent client order id) on every POST.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from execution.exchange_connector import ExchangeConnector
from execution.live_gate import LiveGate, LiveGateBlocked
from security.exchange_credential_service import (
    ExchangeCredentialService,
    ResolvedCredential,
)
from security.identity import AuthenticatedUser
from security.live_arm_store import LiveArmBlocked, LiveArmStore

_ENVIRONMENTS = frozenset({"testnet", "demo", "live"})


class ExecutionIdentityError(RuntimeError):
    code = "execution_identity_invalid"
    status_code = 403


class LiveExecutionUnavailable(ExecutionIdentityError):
    code = "live_execution_unavailable"
    status_code = 503


@dataclass(frozen=True)
class ExecutionIdentity:
    user_id: str
    session_id: str | None
    roles: tuple[str, ...]
    credential_id: str
    environment: str

    def __post_init__(self) -> None:
        if not str(self.user_id or "").strip():
            raise ExecutionIdentityError("user_id obrigatório")
        if not str(self.credential_id or "").strip():
            raise ExecutionIdentityError("credential_id obrigatório")
        if str(self.environment or "").strip().lower() not in _ENVIRONMENTS:
            raise ExecutionIdentityError("environment deve ser testnet, demo ou live")

    @classmethod
    def from_user(
        cls,
        user: AuthenticatedUser,
        *,
        credential_id: str,
        environment: str,
    ) -> "ExecutionIdentity":
        return cls(
            user_id=str(user.user_id),
            session_id=user.session_id,
            roles=tuple(user.roles or ()),
            credential_id=str(credential_id),
            environment=str(environment).strip().lower(),
        )

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"ExecutionIdentity(user={self.user_id!r}, credential={self.credential_id!r}, "
            f"env={self.environment!r})"
        )


class ExecutionConnectorFactory:
    """Builds an `ExchangeConnector` bound to one identity's credential."""

    def __init__(
        self,
        settings: Any,
        credentials: ExchangeCredentialService,
        live_gate: LiveGate,
        *,
        arms: LiveArmStore | None = None,
        risk_guard: Callable[[ExecutionIdentity, ResolvedCredential], bool] | None = None,
    ) -> None:
        self._settings = settings
        self._credentials = credentials
        self._live_gate = live_gate
        self._arms = arms
        self._risk_guard = risk_guard

    def resolve(self, identity: ExecutionIdentity) -> ResolvedCredential:
        return self._credentials.resolve_for_execution(
            identity.user_id,
            identity.credential_id,
            environment=identity.environment,
        )

    def _environment_settings(self, environment: str) -> Any:
        if environment == "testnet":
            base_url = getattr(self._settings, "BINANCE_BASE_URL_TESTNET", "")
        elif environment == "demo":
            base_url = getattr(self._settings, "BINANCE_BASE_URL_DEMO", "")
        elif environment == "live":
            base_url = getattr(self._settings, "BINANCE_LIVE_BASE_URL", "")
        else:  # pragma: no cover - defensive
            raise ExecutionIdentityError("ambiente inválido")
        if not str(base_url or "").strip():
            raise ExecutionIdentityError(f"URL de {environment} não configurada")
        copy = self._settings.model_copy(
            update={"BINANCE_MODE": environment, "BINANCE_BASE_URL": base_url}
        )
        return copy

    def _build_live(self, identity: ExecutionIdentity) -> ExchangeConnector:
        decision = self._live_gate.evaluate(identity.user_id, environment="live")
        if not decision.allowed:
            raise LiveGateBlocked(decision)
        if self._arms is None:
            raise LiveExecutionUnavailable("armadura durável não configurada")
        try:
            self._arms.require_armed(identity.user_id, identity.credential_id)
        except LiveArmBlocked:
            raise
        if not bool(getattr(self._settings, "LIVE_RISK_CONFIG_APPROVED", False)):
            raise LiveExecutionUnavailable("revisão de risco live não aprovada")
        resolved = self.resolve(identity)
        if self._risk_guard is not None and not bool(self._risk_guard(identity, resolved)):
            raise LiveExecutionUnavailable("risk guard recusou a execução live")
        settings = self._environment_settings("live")
        from execution.mainnet_adapter import BinanceMainnetAdapter

        adapter = BinanceMainnetAdapter(settings, credentials=resolved.credentials)
        return ExchangeConnector.from_adapter(settings, adapter)

    def build(self, identity: ExecutionIdentity) -> ExchangeConnector:
        if identity.environment == "live":
            return self._build_live(identity)
        resolved = self.resolve(identity)
        settings = self._environment_settings(identity.environment)
        from execution.binance_adapter import BinanceSpotAdapter

        adapter = BinanceSpotAdapter(settings, credentials=resolved.credentials)
        return ExchangeConnector.from_adapter(settings, adapter)

    def __repr__(self) -> str:  # pragma: no cover
        return (
            "ExecutionConnectorFactory(per_user=True, live="
            f"{'armed' if self._arms is not None else 'no-arm-store'})"
        )

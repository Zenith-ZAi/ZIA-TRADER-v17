"""Avaliador único e determinístico dos gates de negociação (B8).

O avaliador não envia ordens, não altera posições e não substitui o RiskAI.
Ele reúne, em um único relatório auditável, as condições que já existem no
Core e adiciona as verificações que estavam ausentes no boundary do
OrderManager: aprovação de modelo, votação, conta/usuário, posição spot,
kill switch e reconciliação.

Regra central: qualquer ausência ou erro de verificação resulta em HOLD ou
rejeição. Nenhum chamador pode transformar um gate ausente em permissão.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from core.risk_guard import evaluate_circuit_breaker
from execution.live_authorization import (
    autonomous_submission_block_reason,
    live_submission_block_reason,
    requires_live_authorization,
)

GATE_NAMES = {
    "G1": "startup",
    "G2": "market_data_integrity",
    "G3": "signal_validation",
    "G4": "model_approval",
    "G5": "model_voting",
    "G6": "decision_authorization",
    "G7": "risk_management",
    "G8": "account_and_balance",
    "G9": "order_authorization",
    "G10": "position_consistency",
    "G11": "kill_switch",
    "G12": "ledger_reconciliation",
}
GATE_IDS = tuple(GATE_NAMES)
MODEL_NAMES = {"transformer", "lstm", "ensemble"}
VALID_ACTIONS = {"buy", "sell"}


@dataclass(frozen=True)
class GateResult:
    gate_id: str
    passed: bool
    status: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "gate_id": self.gate_id,
            "name": GATE_NAMES[self.gate_id],
            "passed": self.passed,
            "status": self.status,
            "reason": self.reason,
            "details": self.details,
        }


@dataclass(frozen=True)
class GateReport:
    phase: str
    source: str
    symbol: str
    requested_action: str
    effective_action: str
    account_id: str
    allowed: bool
    failed_gate: str | None
    reasons: tuple[str, ...]
    gates: tuple[GateResult, ...]
    risk_validation: dict[str, Any] | None
    evaluated_at: datetime
    audit_error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "source": self.source,
            "symbol": self.symbol,
            "requested_action": self.requested_action,
            "effective_action": self.effective_action,
            "account_id": self.account_id,
            "allowed": self.allowed,
            "failed_gate": self.failed_gate,
            "reasons": list(self.reasons),
            "gates": [gate.as_dict() for gate in self.gates],
            "risk_validation": self.risk_validation,
            "evaluated_at": self.evaluated_at.isoformat(),
            "audit_error": self.audit_error,
        }

    @property
    def rejection_reason(self) -> str:
        return "; ".join(self.reasons) if self.reasons else "gate de negociação bloqueou a ordem"


class TradingGateEvaluator:
    """Um único ponto de decisão para entradas, saídas e pré-envio."""

    def __init__(
        self,
        settings: Any,
        db_manager: Any,
        account_id: str,
        market_connector: Any,
        risk_ai: Any,
        execution_engine: Any,
    ):
        self.settings = settings
        self.db_manager = db_manager
        self.account_id = str(account_id or "default_account")
        self.market_connector = market_connector
        self.risk_ai = risk_ai
        self.execution_engine = execution_engine
        self.last_report: GateReport | None = None

    # ------------------------------------------------------------ utilities
    @staticmethod
    def _finite_positive(value: Any) -> bool:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return False
        return math.isfinite(number) and number > 0.0

    @staticmethod
    def _gate(
        gate_id: str,
        passed: bool,
        status: str,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> GateResult:
        return GateResult(gate_id, bool(passed), str(status), str(reason), details or {})

    def _authorization_reason(
        self,
        source: str,
        mode: str,
        order_data: Mapping[str, Any],
        *,
        require_signal: bool = True,
    ) -> str | None:
        """G9 lógico, reutilizado pelo OrderManager antes de consultar saldo."""
        if source == "ai":
            if mode != "auto":
                return "OrderManager está em modo manual"
            if require_signal and order_data.get("signal_validated") is not True:
                return "decisão de IA sem autorização de sinal validada pelo motor"
            redis_cache = getattr(self.execution_engine, "redis_cache", None)
            autonomous_error = autonomous_submission_block_reason(self.settings, redis_cache)
            if autonomous_error:
                return autonomous_error
        elif source == "manual":
            if mode != "manual":
                return "OrderManager está em modo auto"
            if not bool(getattr(self.settings, "MANUAL_TRADING_ENABLED", False)):
                return "negociação manual desabilitada"
        else:
            return "source deve ser manual ou ai"

        if requires_live_authorization(self.settings):
            live_error = live_submission_block_reason(self.settings)
            if live_error:
                return live_error
        return None

    def authorization_reason(self, source: str, mode: str, order_data: Mapping[str, Any]) -> str | None:
        return self._authorization_reason(source, mode, order_data)

    def _kill_switch_reason(self) -> str | None:
        if bool(getattr(self.settings, "EXECUTION_EMERGENCY_DISABLE", False)):
            return "EXECUTION_EMERGENCY_DISABLE ativo"
        checker = getattr(self.execution_engine, "_emergency_block_reason", None)
        if callable(checker):
            try:
                return checker()
            except Exception as exc:  # noqa: BLE001
                return f"kill switch indisponível; execução bloqueada: {exc}"
        return None

    def _account_state(self) -> Any:
        getter = getattr(self.db_manager, "get_account_state", None)
        if not callable(getter):
            return None
        try:
            return getter(self.account_id)
        except Exception:
            return None

    def _persisted_position(self, symbol: str) -> Any:
        getter = getattr(self.db_manager, "get_open_runtime_positions", None)
        if callable(getter):
            try:
                positions = getter(self.account_id)
                for item in positions:
                    canonical = getattr(self.market_connector, "canonical_symbol", lambda value: str(value).upper())
                    if canonical(item.symbol) == canonical(symbol):
                        return item
            except Exception:
                return None
        return None

    def _data_quality_gate(self, order_data: Mapping[str, Any], context: Mapping[str, Any]) -> GateResult:
        price = order_data.get("price")
        if not self._finite_positive(price):
            return self._gate("G2", False, "invalid_price", "preço de mercado ausente, não numérico ou não positivo")
        quality = context.get("data_quality")
        observed_at = order_data.get("quote_observed_at") or context.get("quote_observed_at")
        if isinstance(quality, Mapping):
            if quality.get("valid") is not True:
                return self._gate(
                    "G2",
                    False,
                    "invalid_data_quality",
                    str(quality.get("reason") or "qualidade de mercado inválida"),
                    {"data_quality": dict(quality)},
                )
            observed_at = observed_at or quality.get("last_timestamp") or quality.get("observed_at")
        if observed_at:
            try:
                timestamp = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
            except (TypeError, ValueError):
                return self._gate("G2", False, "invalid_timestamp", "timestamp da cotação inválido")
            max_age = max(1.0, float(getattr(self.settings, "QUOTE_MAX_AGE_SECONDS", 60)))
            if age < -max_age or age > max_age:
                return self._gate(
                    "G2",
                    False,
                    "stale_quote",
                    f"cotação fora da janela de validade ({age:.1f}s > {max_age:.0f}s)",
                    {"observed_at": str(observed_at), "age_seconds": age},
                )
            return self._gate(
                "G2",
                True,
                "valid_data_quality",
                "dados de mercado validados",
                {"observed_at": str(observed_at), "age_seconds": age},
            )
        environment = str(getattr(self.settings, "ENVIRONMENT", "development")).strip().lower()
        if environment in {"production", "prod", "staging"}:
            # B11: em produção/staging, preço sem prova de observação não é
            # cotação verificável. O Sandbox mantém compatibilidade explícita.
            return self._gate(
                "G2",
                False,
                "quote_timestamp_missing",
                "cotação sem timestamp de observação; envio bloqueado em produção/staging",
                {"price": float(price)},
            )
        return self._gate(
            "G2",
            True,
            "price_contract_valid",
            "preço positivo; timestamp ausente aceito apenas em desenvolvimento",
            {"price": float(price)},
        )

    def _model_approval_gate(self, order_data: Mapping[str, Any], context: Mapping[str, Any]) -> GateResult:
        if str(order_data.get("source") or context.get("execution_source") or "") == "manual":
            return self._gate("G4", True, "not_applicable_manual", "ordem manual não depende de aprovação de modelo")
        vote = context.get("model_vote")
        if not isinstance(vote, Mapping):
            return self._gate("G4", False, "model_vote_missing", "voto de modelo ausente no contexto da ordem")
        if vote.get("approved") is not True:
            return self._gate(
                "G4",
                False,
                "model_not_approved",
                "nenhum conjunto de modelos aprovado para autorizar execução autônoma",
                {"approval": vote.get("approval")},
            )
        versions = vote.get("model_versions")
        if not isinstance(versions, Mapping) or set(versions) != MODEL_NAMES or any(not str(value or "") for value in versions.values()):
            return self._gate("G4", False, "model_versions_incomplete", "versões dos três modelos ausentes ou incompletas")
        return self._gate("G4", True, "approved", "modelos aprovados e versionados", {"model_versions": dict(versions)})

    def _model_voting_gate(self, order_data: Mapping[str, Any], context: Mapping[str, Any]) -> GateResult:
        if str(order_data.get("source") or context.get("execution_source") or "") == "manual":
            return self._gate("G5", True, "not_applicable_manual", "ordem manual não depende de votação de modelo")
        vote = context.get("model_vote")
        if not isinstance(vote, Mapping):
            return self._gate("G5", False, "model_vote_missing", "voto de modelo ausente")
        status = str(vote.get("status") or "")
        action = str(vote.get("action") or "hold").lower()
        requested = str(order_data.get("action") or "").lower()
        try:
            confidence = float(vote.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if status != "ready":
            return self._gate("G5", False, f"vote_{status or 'invalid'}", str(vote.get("reason") or "votação não está pronta"), {"vote": dict(vote)})
        if action not in VALID_ACTIONS or action != requested:
            return self._gate("G5", False, "vote_action_mismatch", f"voto {action} não confirma a ordem {requested}")
        minimum = float(getattr(self.settings, "MIN_CONFIDENCE_THRESHOLD", 0.0))
        if not math.isfinite(confidence) or confidence < minimum:
            return self._gate("G5", False, "vote_low_confidence", "confiança do voto abaixo do threshold")
        return self._gate("G5", True, "vote_ready", "votação pronta e coerente", {"action": action, "confidence": confidence})

    def _signal_gate(self, order_data: Mapping[str, Any], source: str, context: Mapping[str, Any]) -> GateResult:
        action = str(order_data.get("action") or "").lower()
        try:
            quantity = float(order_data.get("quantity") or 0.0)
        except (TypeError, ValueError):
            quantity = 0.0
        if action not in VALID_ACTIONS or quantity <= 0 or not order_data.get("symbol"):
            return self._gate("G3", False, "invalid_order_fields", "símbolo, ação ou quantidade inválidos")
        if source == "ai":
            if order_data.get("signal_validated") is not True:
                return self._gate("G3", False, "signal_not_validated", "decisão de IA sem autorização de sinal validada pelo motor")
            trend = context.get("trend_alignment")
            if not isinstance(trend, Mapping) or trend.get("passed") is not True:
                return self._gate("G3", False, "trend_alignment_missing", "TrendAlignmentFilter ausente ou reprovado; entrada IA bloqueada")
            try:
                confidence = float(order_data.get("confidence") or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            if not math.isfinite(confidence) or confidence < float(getattr(self.settings, "MIN_CONFIDENCE_THRESHOLD", 0.0)):
                return self._gate("G3", False, "low_confidence", "confiança da decisão abaixo do threshold")
        return self._gate("G3", True, "signal_valid", "sinal e campos da ordem validados")

    def _decision_gate(self, order_data: Mapping[str, Any], source: str, context: Mapping[str, Any]) -> GateResult:
        if source == "manual":
            return self._gate("G6", True, "manual_decision", "decisão manual explícita")
        snapshot = context.get("decision_snapshot")
        if isinstance(snapshot, Mapping):
            if str(snapshot.get("action") or "").lower() != str(order_data.get("action") or "").lower():
                return self._gate("G6", False, "snapshot_action_mismatch", "Decision Snapshot não confirma a ação")
            return self._gate("G6", True, "snapshot_verified", "Decision Snapshot confirma a ação", {"snapshot_id": snapshot.get("snapshot_id")})
        # Compatibilidade transitória: o Core passa model_vote; o snapshot
        # completo é obrigatório quando presente e será endurecido na B9.
        if isinstance(context.get("model_vote"), Mapping):
            return self._gate("G6", True, "model_vote_decision", "decisão sustentada pelo relatório de votação")
        return self._gate("G6", False, "decision_evidence_missing", "nenhuma evidência de decisão autorizada foi fornecida")

    def _risk_gate(
        self,
        order_data: Mapping[str, Any],
        account_balance: float,
        context: Mapping[str, Any],
        account_state: Any,
    ) -> tuple[GateResult, dict[str, Any] | None]:
        if self.risk_ai is None:
            return self._gate("G7", False, "risk_engine_missing", "RiskAI indisponível; entrada bloqueada"), None
        try:
            validation = self.risk_ai.validate_order(dict(order_data), float(account_balance), dict(context))
        except Exception as exc:  # noqa: BLE001
            return self._gate("G7", False, "risk_exception", f"validação de risco falhou: {exc}"), None
        if not isinstance(validation, Mapping) or validation.get("valid") is not True:
            reason = validation.get("reason", "risco rejeitado") if isinstance(validation, Mapping) else "resposta de risco inválida"
            return self._gate("G7", False, "risk_rejected", str(reason), {"risk": dict(validation) if isinstance(validation, Mapping) else {}}), None
        if account_state is not None:
            try:
                daily = self.db_manager.get_daily_pnl(self.account_id, datetime.now(timezone.utc).replace(tzinfo=None))
                circuit = evaluate_circuit_breaker(
                    float(account_balance),
                    float(getattr(account_state, "initial_capital", 0.0) or 0.0),
                    float(getattr(daily, "pnl", 0.0) if daily is not None else 0.0),
                    self.settings,
                )
            except Exception as exc:  # noqa: BLE001
                return self._gate("G7", False, "circuit_breaker_unavailable", f"circuit breaker indisponível: {exc}"), None
            if circuit.get("tripped"):
                return self._gate("G7", False, "circuit_breaker_tripped", str(circuit.get("reason") or "circuit breaker acionado"), {"circuit_breaker": circuit}), None
        return self._gate("G7", True, "risk_approved", "risco aprovado", {"risk": dict(validation)}), dict(validation)

    def _account_gate(self, account_balance: float, account_state: Any, user_id: str | None) -> GateResult:
        if not self.account_id:
            return self._gate("G8", False, "account_missing", "account_id ausente")
        tenant_mode = str(getattr(self.settings, "TENANT_MODE", "single")).strip().lower()
        if tenant_mode != "single":
            return self._gate(
                "G8",
                False,
                "multi_tenant_unsupported",
                "isolamento multi-tenant não implementado; execução bloqueada",
            )
        if account_state is None:
            return self._gate("G8", False, "account_state_missing", "estado persistente da conta indisponível")
        if not math.isfinite(float(account_balance)) or float(account_balance) <= 0.0:
            return self._gate("G8", False, "balance_invalid", "saldo verificável insuficiente/indisponível")
        return self._gate(
            "G8",
            True,
            "account_verified",
            "conta e saldo verificáveis",
            {
                "account_id": self.account_id,
                "tenant_mode": tenant_mode,
                "user_context": bool(user_id),
                "balance": float(account_balance),
            },
        )

    def _order_authorization_gate(
        self,
        source: str,
        mode: str,
        order_data: Mapping[str, Any],
        *,
        require_signal: bool = True,
    ) -> GateResult:
        reason = self._authorization_reason(source, mode, order_data, require_signal=require_signal)
        if reason:
            return self._gate("G9", False, "authorization_rejected", reason)
        return self._gate("G9", True, "authorization_approved", "modo, fonte e flags de execução autorizados")

    def _position_gate(self, order_data: Mapping[str, Any], source: str, persisted: Any) -> GateResult:
        action = str(order_data.get("action") or "").lower()
        if action == "sell" and persisted is None:
            return self._gate("G10", False, "spot_sell_without_position", "venda spot exige posição persistida; short não é permitido")
        if persisted is not None:
            try:
                position_quantity = float(persisted.quantity)
            except (TypeError, ValueError):
                return self._gate("G10", False, "position_invalid", "posição persistida com quantidade inválida")
            if action == "sell":
                try:
                    requested = float(order_data.get("quantity") or position_quantity)
                except (TypeError, ValueError):
                    return self._gate("G10", False, "exit_quantity_invalid", "quantidade de saída inválida")
                if requested <= 0 or requested > position_quantity + 1e-12:
                    return self._gate("G10", False, "oversell", f"saída de {requested} excede a posição de {position_quantity}")
            return self._gate("G10", True, "position_consistent", "posição persistida consistente", {"position_quantity": position_quantity})
        return self._gate("G10", True, "no_position_buy", "entrada BUY sem posição prévia")

    def _ledger_gate(self, reconciliation_error: str | None, risk_validation: Mapping[str, Any] | None) -> GateResult:
        if reconciliation_error:
            return self._gate("G12", False, "reconciliation_blocked", str(reconciliation_error))
        period = (risk_validation or {}).get("period_risk")
        if isinstance(period, Mapping) and period.get("required") and period.get("allowed") is not True:
            return self._gate("G12", False, "period_ledger_unverified", str(period.get("reason") or "ledger de período não verificado"))
        return self._gate("G12", True, "reconciled", "reconciliação e ledger verificáveis")

    def _audit(self, report: GateReport) -> GateReport:
        writer = getattr(self.db_manager, "create_system_log", None)
        if not callable(writer):
            return report
        payload = {
            "phase": report.phase,
            "allowed": report.allowed,
            "effective_action": report.effective_action,
            "failed_gate": report.failed_gate,
            "reasons": list(report.reasons),
            "gates": [gate.as_dict() for gate in report.gates],
        }
        try:
            writer(
                "INFO" if report.allowed else "WARNING",
                json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)[:6000],
                "TradingGates",
                self.account_id,
            )
        except Exception as exc:  # noqa: BLE001
            failed = GateResult("G12", False, "audit_write_failed", f"auditoria do gate não pôde ser persistida: {exc}")
            gates = tuple(list(report.gates) + [failed])
            return GateReport(
                phase=report.phase,
                source=report.source,
                symbol=report.symbol,
                requested_action=report.requested_action,
                effective_action="hold",
                account_id=report.account_id,
                allowed=False,
                failed_gate="G12",
                reasons=tuple(list(report.reasons) + [failed.reason]),
                gates=gates,
                risk_validation=report.risk_validation,
                evaluated_at=report.evaluated_at,
                audit_error=str(exc),
            )
        return report

    def _finalize(
        self,
        *,
        phase: str,
        source: str,
        order_data: Mapping[str, Any],
        gates: list[GateResult],
        risk_validation: dict[str, Any] | None = None,
    ) -> GateReport:
        failed = next((gate for gate in gates if not gate.passed), None)
        allowed = failed is None
        requested = str(order_data.get("action") or "hold").lower()
        effective = requested if allowed and requested in VALID_ACTIONS else "hold"
        reasons = tuple(gate.reason for gate in gates if not gate.passed)
        report = GateReport(
            phase=phase,
            source=source,
            symbol=str(order_data.get("symbol") or ""),
            requested_action=requested,
            effective_action=effective,
            account_id=self.account_id,
            allowed=allowed,
            failed_gate=failed.gate_id if failed else None,
            reasons=reasons,
            gates=tuple(gates),
            risk_validation=risk_validation,
            evaluated_at=datetime.now(timezone.utc),
        )
        report = self._audit(report)
        self.last_report = report
        return report

    # ------------------------------------------------------------- entries
    def evaluate_entry(
        self,
        order_data: Mapping[str, Any],
        *,
        source: str,
        mode: str,
        account_balance: float,
        market_context: Mapping[str, Any] | None,
        user_id: str | None,
        reconciliation_error: str | None,
        startup_validated: bool | None = None,
    ) -> GateReport:
        context = dict(market_context or {})
        context.setdefault("execution_source", source)
        account_state = self._account_state()
        persisted = self._persisted_position(str(order_data.get("symbol") or ""))
        gates: list[GateResult] = []
        startup_ok = bool(startup_validated) if startup_validated is not None else bool(getattr(self.market_connector, "is_connected", False))
        gates.append(self._gate("G1", startup_ok, "startup_ready" if startup_ok else "startup_unverified", "runtime/conexão inicializados" if startup_ok else "runtime ou conexão não comprovados"))
        gates.append(self._data_quality_gate(order_data, context))
        gates.append(self._signal_gate(order_data, source, context))
        gates.append(self._model_approval_gate(order_data, context))
        gates.append(self._model_voting_gate(order_data, context))
        gates.append(self._decision_gate(order_data, source, context))
        risk_gate, risk_validation = self._risk_gate(order_data, account_balance, context, account_state)
        gates.append(risk_gate)
        gates.append(self._account_gate(account_balance, account_state, user_id))
        gates.append(self._order_authorization_gate(source, mode, order_data))
        gates.append(self._position_gate(order_data, source, persisted))
        kill_reason = self._kill_switch_reason()
        gates.append(self._gate("G11", kill_reason is None, "clear" if kill_reason is None else "kill_switch_active", kill_reason or "kill switch livre"))
        gates.append(self._ledger_gate(reconciliation_error, risk_validation))
        return self._finalize(phase="entry", source=source, order_data=order_data, gates=gates, risk_validation=risk_validation)

    # --------------------------------------------------------------- exits
    def evaluate_exit(
        self,
        order_data: Mapping[str, Any],
        *,
        source: str,
        mode: str,
        position: Mapping[str, Any],
        price: float,
        market_context: Mapping[str, Any] | None,
        reconciliation_error: str | None,
    ) -> GateReport:
        context = dict(market_context or {})
        context.setdefault("execution_source", source)
        gates: list[GateResult] = []
        gates.append(self._gate("G1", bool(getattr(self.market_connector, "is_connected", False)), "startup_ready" if getattr(self.market_connector, "is_connected", False) else "startup_unverified", "runtime/conexão para saída"))
        gates.append(self._data_quality_gate({**dict(order_data), "price": price}, context))
        try:
            quantity = float(order_data.get("quantity") or position.get("quantity") or 0.0)
        except (TypeError, ValueError):
            quantity = 0.0
        if quantity <= 0 or not position.get("symbol"):
            gates.append(self._gate("G3", False, "invalid_exit_fields", "posição ou quantidade de saída inválida"))
        else:
            gates.append(self._gate("G3", True, "exit_signal_valid", "saída de redução validada"))
        gates.append(self._gate("G4", True, "not_applicable_exit", "redução não exige novo voto de modelo"))
        gates.append(self._gate("G5", True, "not_applicable_exit", "redução não exige nova votação"))
        gates.append(self._gate("G6", True, "exit_decision", "decisão de redução autorizada"))
        risk_validation: dict[str, Any] | None = None
        if self.risk_ai is None:
            gates.append(self._gate("G7", False, "risk_engine_missing", "RiskAI indisponível"))
        else:
            try:
                validation = self.risk_ai.validate_exit(dict(position), float(price), context)
            except Exception as exc:  # noqa: BLE001
                validation = {"valid": False, "reason": f"validação de saída falhou: {exc}"}
            if isinstance(validation, Mapping) and validation.get("valid") is True:
                risk_validation = dict(validation)
                gates.append(self._gate("G7", True, "exit_risk_approved", "risco de saída aprovado", {"risk": risk_validation}))
            else:
                reason = validation.get("reason", "saída rejeitada") if isinstance(validation, Mapping) else "resposta inválida"
                gates.append(self._gate("G7", False, "exit_risk_rejected", str(reason)))
        gates.append(self._account_gate(1.0, self._account_state(), None))
        gates.append(self._order_authorization_gate(source, mode, order_data, require_signal=False))
        position_quantity = float(position.get("quantity") or 0.0)
        gates.append(self._position_gate({"symbol": position.get("symbol"), "action": "sell", "quantity": quantity}, source, SimplePosition(position.get("symbol"), position_quantity)))
        kill_reason = self._kill_switch_reason()
        gates.append(self._gate("G11", kill_reason is None, "clear" if kill_reason is None else "kill_switch_active", kill_reason or "kill switch livre"))
        gates.append(self._ledger_gate(reconciliation_error, risk_validation))
        return self._finalize(phase="exit", source=source, order_data={"symbol": position.get("symbol"), "action": "sell"}, gates=gates, risk_validation=risk_validation)

    # ------------------------------------------------------------ pre-send
    def evaluate_pre_send(
        self,
        order_data: Mapping[str, Any],
        *,
        source: str,
        mode: str,
        reconciliation_error: str | None,
        is_exit: bool = False,
    ) -> GateReport:
        authorization_error = self._authorization_reason(
            source, mode, order_data, require_signal=not is_exit
        )
        kill_reason = self._kill_switch_reason()
        gates = [
            self._gate("G1", bool(getattr(self.market_connector, "is_connected", False)), "startup_ready" if getattr(self.market_connector, "is_connected", False) else "startup_unverified", "runtime/conexão para envio"),
            self._gate("G2", self._finite_positive(order_data.get("price")), "price_contract_valid" if self._finite_positive(order_data.get("price")) else "invalid_price", "preço de envio"),
            self._gate("G3", str(order_data.get("action") or "").lower() in VALID_ACTIONS and self._finite_positive(order_data.get("quantity")), "send_fields_valid" if str(order_data.get("action") or "").lower() in VALID_ACTIONS and self._finite_positive(order_data.get("quantity")) else "invalid_send_fields", "campos de envio"),
            self._gate("G4", True, "already_approved", "aprovação verificada antes da pendência"),
            self._gate("G5", True, "already_approved", "votação verificada antes da pendência"),
            self._gate("G6", True, "already_authorized", "decisão verificada antes da pendência"),
            self._gate("G7", True, "already_approved", "risco verificado antes da pendência"),
            self._gate("G8", True, "already_approved", "conta verificada antes da pendência"),
            self._gate("G9", authorization_error is None, "authorization_approved" if authorization_error is None else "authorization_rejected", authorization_error or "autorização de envio"),
            self._gate("G10", True, "already_approved", "posição verificada antes da pendência"),
            self._gate("G11", kill_reason is None, "clear" if kill_reason is None else "kill_switch_active", kill_reason or "kill switch livre"),
            self._ledger_gate(reconciliation_error, None),
        ]
        return self._finalize(phase="pre_send", source=source, order_data=order_data, gates=gates)


class SimplePosition:
    """Adapter mínimo para reutilizar o gate de posição sem ORM."""

    def __init__(self, symbol: Any, quantity: float):
        self.symbol = symbol
        self.quantity = float(quantity)

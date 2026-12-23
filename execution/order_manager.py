"""Orquestração segura de ordens manuais e decisões da IA."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict

from execution.live_authorization import (
    autonomous_submission_block_reason,
    live_submission_block_reason,
    requires_live_authorization,
)
from execution.market_connector import MarketConnector
from execution.trading_gates import TradingGateEvaluator
from risk.risk_ai import RiskAI
from core.risk_guard import evaluate_circuit_breaker


class OrderManagerError(ValueError):
    pass


@dataclass
class PendingOrder:
    token: str
    order_data: Dict[str, Any]
    source: str
    market_context: Dict[str, Any] = field(default_factory=dict)
    signal_validated: bool = False
    # B4: identidade que pediu a confirmação; `None` apenas no caminho legado.
    user_id: str | None = None
    # B7: entradas e reduções de posição compartilham o mesmo fluxo de confirmação.
    kind: str = "entry"
    # B8: relatório G1-G12 reavaliado na confirmação.
    gate_report: Dict[str, Any] = field(default_factory=dict)


class OrderManager:
    """Mantém autorização e gates de segurança entre intenção e envio."""

    VALID_MODES = {"manual", "auto"}

    def __init__(self, settings: Any, market_connector: MarketConnector, execution_engine: Any):
        self.settings = settings
        self.market_connector = market_connector
        self.execution_engine = execution_engine
        self.db_manager = getattr(execution_engine, "db_manager", None)
        self.account_id = str(getattr(execution_engine, "account_id", "default_account"))
        self.risk_ai = RiskAI(settings, self.db_manager, self.account_id) if self.db_manager is not None else None
        self.gates = TradingGateEvaluator(
            settings,
            self.db_manager,
            self.account_id,
            self.market_connector,
            self.risk_ai,
            self.execution_engine,
        )
        self.mode = str(getattr(settings, "ORDER_MANAGER_MODE", "manual")).lower()
        if self.mode not in self.VALID_MODES:
            raise OrderManagerError("ORDER_MANAGER_MODE deve ser manual ou auto")
        self.confirmation_required = bool(getattr(settings, "ORDER_CONFIRMATION_REQUIRED", True))
        self._pending: Dict[str, PendingOrder] = {}
        self._order_owners: dict[str, str] = {}

    @staticmethod
    def parse_command(command: str, market: str = "crypto") -> Dict[str, Any]:
        match = re.fullmatch(r"\s*(comprar|vender|buy|sell)\s+([A-Za-z0-9_./-]+)\s+([0-9]+(?:[.,][0-9]+)?)\s*", command, flags=re.IGNORECASE)
        if not match:
            raise OrderManagerError("use: comprar BTC 0.01 ou vender EURUSD 1000")
        raw_action, raw_symbol, raw_quantity = match.groups()
        action = "buy" if raw_action.lower() in {"comprar", "buy"} else "sell"
        quantity = float(raw_quantity.replace(",", "."))
        if quantity <= 0:
            raise OrderManagerError("quantity deve ser positiva")
        compact = raw_symbol.upper().replace("-", "").replace("_", "")
        if market in {"forex", "fx"} and len(compact) == 6 and "/" not in raw_symbol:
            symbol = f"{compact[:3]}/{compact[3:]}"
        elif market in {"crypto", "binance"} and "/" not in raw_symbol:
            symbol = f"{compact[:-4]}/USDT" if compact.endswith("USDT") else f"{compact}/USDT"
        else:
            symbol = raw_symbol.upper()
        return {"symbol": symbol, "action": action, "order_type": "market", "quantity": quantity}

    def set_mode(self, mode: str) -> str:
        normalized = str(mode).lower().strip()
        if normalized not in self.VALID_MODES:
            raise OrderManagerError("mode deve ser manual ou auto")
        self.mode = normalized
        return self.mode

    def pending(self, *, user_id: str | None = None) -> list[Dict[str, Any]]:
        return [
            {
                "token": item.token,
                "source": item.source,
                "order_data": dict(item.order_data),
                "user_id": item.user_id,
            }
            for item in self._pending.values()
            if user_id is None or item.user_id == user_id
        ]

    def _live_adapter_selected(self) -> bool:
        return requires_live_authorization(self.settings)

    def _autonomous_entry_block_reason(self) -> str | None:
        redis_cache = getattr(self.execution_engine, "redis_cache", None)
        return autonomous_submission_block_reason(self.settings, redis_cache)

    def _authorized(self, source: str, order_data: Dict[str, Any]) -> str | None:
        """Compatibilidade: a decisão real é do avaliador central G1-G12."""
        gates = getattr(self, "gates", None)
        if gates is not None:
            return gates.authorization_reason(source, self.mode, order_data)
        # Instâncias construídas por testes legados via object.__new__ não
        # possuem avaliador; ainda assim não podem liberar adapter live sem
        # as três flags. Este fallback não é usado pelo runtime normal.
        if requires_live_authorization(self.settings):
            return live_submission_block_reason(self.settings)
        return None

    async def _ensure_execution_ready(self, source: str) -> str | None:
        if not bool(getattr(self.market_connector, "is_connected", False)):
            return "adapter desconectado; envio bloqueado"
        if not callable(getattr(self.market_connector, "place_order", None)):
            return "adapter sem capacidade de submissão"
        reconciler = getattr(self.execution_engine, "reconciler", None)
        if reconciler is None or not callable(getattr(reconciler, "reconcile", None)):
            return "reconciliador/idempotência indisponível; envio bloqueado"
        try:
            result = await reconciler.reconcile()
        except Exception as exc:
            return f"reconciliação falhou; envio bloqueado: {exc}"
        if not isinstance(result, dict) or result.get("status") != "ok":
            return f"reconciliação não está saudável/completa; envio bloqueado: {result}"
        return None

    async def _normalize_order_values(self, order_data: Dict[str, Any]) -> str | None:
        """Aplica stepSize/tickSize/minNotional do adapter antes dos gates.

        O arredondamento nunca pode aumentar a quantidade solicitada nem
        transformar um valor inválido em permissão. Adapter sem normalizador
        explícito mantém o contrato anterior (compatibilidade B1-B7).
        """
        normalizer = getattr(self.market_connector, "normalize_order_values", None)
        if not callable(normalizer):
            return None
        try:
            requested = float(order_data.get("quantity") or 0.0)
            normalized = await normalizer(
                str(order_data.get("symbol") or ""),
                requested,
                float(order_data["price"]) if order_data.get("price") is not None else None,
            )
        except Exception as exc:  # noqa: BLE001
            return f"filtros/precisão da exchange rejeitaram a ordem: {exc}"
        if not isinstance(normalized, dict):
            return "normalizador da exchange retornou resposta inválida"
        try:
            quantity = float(normalized.get("quantity", requested))
            price = float(normalized.get("price", order_data.get("price") or 0.0))
        except (TypeError, ValueError):
            return "normalizador da exchange retornou quantidade/preço inválido"
        if quantity <= 0.0 or quantity > requested + max(abs(requested) * 1e-9, 1e-12):
            return "quantidade normalizada inválida ou acima da solicitada"
        order_data["quantity"] = quantity
        if price > 0.0:
            order_data["price"] = price
        order_data["exchange_normalization"] = {
            "requested_quantity": requested,
            "quantity": quantity,
            "price": price,
        }
        return None

    async def _stamp_quote_observation(self, order_data: Dict[str, Any]) -> None:
        """Ancora o timestamp em uma leitura real, sem confiar no relógio do cliente.

        O preço pode vir do frontend (ordem manual) ou de um plano de execução.
        Se não houver `quote_observed_at`, consulta o mercado uma vez e registra
        o instante da observação. Falha de mercado não inventa timestamp; G2
        decide conforme o ambiente (fail-closed em produção/staging).
        """
        if order_data.get("quote_observed_at"):
            return
        getter = getattr(self.market_connector, "get_market_data", None)
        if not callable(getter):
            return
        try:
            market = await getter(str(order_data.get("symbol") or ""))
        except Exception:
            return
        if isinstance(market, dict) and market.get("last"):
            order_data["quote_observed_at"] = datetime.now(timezone.utc).isoformat()

    def _circuit_breaker_reason(self, account_balance: float, account_state: Any) -> str | None:
        if account_state is None:
            return "estado persistente da conta indisponível; entrada bloqueada"
        daily = self.db_manager.get_daily_pnl(self.account_id, datetime.now(timezone.utc).replace(tzinfo=None))
        assessment = evaluate_circuit_breaker(
            account_balance,
            float(account_state.initial_capital or 0.0),
            float(daily.pnl) if daily is not None else 0.0,
            self.settings,
        )
        return assessment["reason"] if assessment["tripped"] else None

    async def _manual_exit_candidate(
        self,
        order_data: Dict[str, Any],
        source: str,
        market_context: Dict[str, Any] | None,
    ) -> tuple[bool, Dict[str, Any] | None]:
        """Transforma uma venda manual de posição persistida em redução validada.

        Retorna ``(False, None)`` quando não há posição aberta e a venda deve
        seguir o fluxo normal de entrada. Retorna ``(True, payload)`` quando a
        ordem é uma redução; o payload ainda passa pelo mesmo ``_execute``.
        """
        if source != "manual" or str(order_data.get("action", "")).lower() != "sell":
            return False, None
        if self.risk_ai is None or self.db_manager is None:
            return True, {"status": "rejected", "source": source, "reason": "validador/persistência de risco indisponível"}
        symbol = self.market_connector.canonical_symbol(str(order_data.get("symbol") or ""))
        positions = self.db_manager.get_open_runtime_positions(self.account_id)
        persisted = next(
            (item for item in positions if self.market_connector.canonical_symbol(item.symbol) == symbol),
            None,
        )
        if persisted is None:
            return False, None
        persisted_quantity = float(persisted.quantity)
        try:
            requested_quantity = float(order_data.get("quantity") or persisted_quantity)
            price = float(order_data.get("price") or 0.0)
        except (TypeError, ValueError):
            return True, {"status": "rejected", "source": source, "reason": "quantidade ou preço de saída inválido"}
        if requested_quantity <= 0 or requested_quantity > persisted_quantity + 1e-12:
            return True, {
                "status": "rejected",
                "source": source,
                "reason": f"saída de {requested_quantity} inválida para posição de {persisted_quantity}",
            }
        order_data["quantity"] = requested_quantity
        order_data["price"] = price
        normalization_error = await self._normalize_order_values(order_data)
        if normalization_error:
            return True, {"status": "rejected", "source": source, "reason": normalization_error}
        requested_quantity = float(order_data["quantity"])
        price = float(order_data.get("price") or price)
        await self._stamp_quote_observation(order_data)
        try:
            balances = await self.market_connector.get_account_balance()
        except Exception as exc:
            return True, {"status": "rejected", "source": source, "reason": f"saldo para validar saída indisponível: {exc}"}
        context = dict(market_context or {})
        context["exchange_balances"] = balances
        position = {
            "symbol": symbol,
            "action": str(persisted.action),
            "quantity": requested_quantity,
            "entry_price": float(persisted.entry_price),
            "exit_reason": "manual_close",
        }
        readiness_error = await self._ensure_execution_ready(source)
        report = self.gates.evaluate_exit(
            {**order_data, "quantity": requested_quantity, "price": price},
            source=source,
            mode=self.mode,
            position=position,
            price=price,
            market_context=context,
            reconciliation_error=readiness_error,
        )
        if not report.allowed:
            return True, {
                "status": "rejected",
                "source": source,
                "reason": report.rejection_reason,
                "gate_report": report.as_dict(),
            }
        return True, {
            **(report.risk_validation or {}),
            "market_type": order_data.get("market_type"),
            "exit_reason": "manual_close",
            "gate_report": report.as_dict(),
        }

    async def submit(
        self,
        order_data: Dict[str, Any],
        source: str = "manual",
        confirmed: bool = False,
        market_context: Dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> Dict[str, Any]:
        source = str(source).lower()
        if source not in {"manual", "ai"}:
            raise OrderManagerError("source deve ser manual ou ai")
        normalized = dict(order_data)
        authorization_error = self._authorized(source, normalized)
        if authorization_error:
            return {"status": "rejected", "source": source, "reason": authorization_error}

        action = str(normalized.get("action", "")).lower()
        try:
            quantity = float(normalized.get("quantity", 0.0) or 0.0)
        except (TypeError, ValueError):
            quantity = 0.0
        if action not in {"buy", "sell"} or quantity <= 0 or not normalized.get("symbol"):
            raise OrderManagerError("ordem inválida")
        normalized["symbol"] = self.market_connector.canonical_symbol(str(normalized["symbol"]))
        signal_validated = normalized.get("signal_validated", False)
        if source == "ai" and signal_validated is not True:
            return {"status": "rejected", "source": source, "reason": "decisão de IA sem autorização de sinal validada pelo motor"}
        if source == "ai":
            trend_alignment = (market_context or {}).get("trend_alignment")
            if not isinstance(trend_alignment, dict) or trend_alignment.get("passed") is not True:
                return {
                    "status": "rejected",
                    "source": source,
                    "reason": "TrendAlignmentFilter ausente ou reprovado; entrada IA bloqueada",
                }
        if not normalized.get("price"):
            try:
                market = await self.market_connector.get_market_data(normalized["symbol"])
                normalized["price"] = float(market.get("last") or market.get("ask") or 0.0)
                normalized["quote_observed_at"] = datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                return {"status": "rejected", "source": source, "reason": f"cotação indisponível: {exc}"}

        await self._stamp_quote_observation(normalized)

        if float(normalized.get("quantity") or 0.0) > 0.0:
            normalization_error = await self._normalize_order_values(normalized)
            if normalization_error:
                return {"status": "rejected", "source": source, "order": normalized, "reason": normalization_error}

        is_exit, exit_payload = await self._manual_exit_candidate(normalized, source, market_context)
        if is_exit:
            if exit_payload is None:
                return {"status": "rejected", "source": source, "reason": "saída manual não preparada"}
            if exit_payload.get("status") == "rejected":
                return exit_payload
            if self.confirmation_required and not confirmed:
                for pending in self._pending.values():
                    same_symbol = pending.order_data.get("symbol") == exit_payload.get("symbol")
                    same_action = pending.order_data.get("action") == exit_payload.get("action")
                    same_owner = pending.user_id == user_id
                    if pending.kind == "exit" and pending.source == source and same_symbol and same_action and same_owner:
                        return {
                            "status": "pending_confirmation",
                            "confirmation_required": True,
                            "confirmation_token": pending.token,
                            "order": pending.order_data,
                            "deduplicated": True,
                            "kind": "exit",
                            "gate_report": pending.gate_report,
                        }
                token = secrets.token_urlsafe(18)
                self._pending[token] = PendingOrder(
                    token,
                    exit_payload,
                    source,
                    dict(market_context or {}),
                    user_id=user_id,
                    kind="exit",
                    gate_report=exit_payload.get("gate_report", {}),
                )
                return {
                    "status": "pending_confirmation",
                    "confirmation_required": True,
                    "confirmation_token": token,
                    "order": exit_payload,
                    "kind": "exit",
                    "gate_report": exit_payload.get("gate_report", {}),
                }
            return await self._execute(exit_payload, source, is_exit=True)

        if self.risk_ai is None or self.db_manager is None:
            return {"status": "rejected", "source": source, "reason": "validador/persistência de risco indisponível"}
        try:
            balances = await self.market_connector.get_account_balance()
        except Exception as exc:
            return {"status": "rejected", "source": source, "reason": f"saldo da exchange indisponível: {exc}"}
        if not isinstance(balances, dict):
            return {"status": "rejected", "source": source, "reason": "resposta de saldo inválida"}
        account_state = self.db_manager.get_account_state(self.account_id)
        account_balance = self.risk_ai.quote_equivalent_balance(balances, normalized["symbol"], float(normalized["price"]))
        if account_balance <= 0 and not self._live_adapter_selected() and source == "manual" and account_state is not None:
            account_balance = float(account_state.balance or 0.0)
        context = dict(market_context or {})
        context["exchange_balances"] = balances
        context["execution_source"] = source
        readiness_error = await self._ensure_execution_ready(source)
        report = self.gates.evaluate_entry(
            normalized,
            source=source,
            mode=self.mode,
            account_balance=account_balance,
            market_context=context,
            user_id=user_id,
            reconciliation_error=readiness_error,
        )
        if not report.allowed:
            return {
                "status": "rejected",
                "source": source,
                "order": normalized,
                "reason": report.rejection_reason,
                "failed_gate": report.failed_gate,
                "gate_report": report.as_dict(),
            }
        validation = dict(report.risk_validation or {})
        normalized.update(validation)
        normalized["source"] = source
        normalized["signal_validated"] = signal_validated is True
        normalized["gate_report"] = report.as_dict()
        if self.confirmation_required and not confirmed:
            for pending in self._pending.values():
                same_symbol = pending.order_data.get("symbol") == normalized.get("symbol")
                same_action = pending.order_data.get("action") == normalized.get("action")
                same_owner = pending.user_id == user_id
                if pending.kind == "entry" and pending.source == source and same_symbol and same_action and same_owner:
                    return {"status": "pending_confirmation", "confirmation_required": True, "confirmation_token": pending.token, "order": pending.order_data, "deduplicated": True, "gate_report": pending.gate_report}
            token = secrets.token_urlsafe(18)
            self._pending[token] = PendingOrder(
                token,
                normalized,
                source,
                context,
                signal_validated=signal_validated is True,
                user_id=user_id,
                gate_report=report.as_dict(),
            )
            return {"status": "pending_confirmation", "confirmation_required": True, "confirmation_token": token, "order": normalized, "gate_report": report.as_dict()}
        return await self._execute(normalized, source, user_id=user_id)

    async def confirm(
        self, token: str, approved: bool = True, *, user_id: str | None = None
    ) -> Dict[str, Any]:
        pending = self._pending.get(str(token))
        if pending is None:
            raise OrderManagerError("token de confirmação inexistente ou expirado")
        # B4: a confirmação é vinculada ao usuário que criou a pendência.
        if pending.user_id is not None and str(user_id or "") != str(pending.user_id):
            raise OrderManagerError("token de confirmação pertence a outro usuário")
        self._pending.pop(str(token), None)
        if not approved:
            return {"status": "cancelled", "confirmation_token": token, "order": pending.order_data}
        if pending.kind == "exit":
            # Revalida a redução no instante da confirmação; não reutiliza o
            # relatório anterior como autorização eterna.
            result = await self.submit_exit(
                dict(pending.order_data),
                source=pending.source,
                market_context=pending.market_context,
                user_id=user_id,
            )
            result["confirmation_token"] = token
            return result
        # Revalida autorização, saldo, risco, circuito e reconciliação no instante da confirmação.
        order = dict(pending.order_data)
        order.pop("source", None)
        if pending.source == "ai" and pending.signal_validated:
            order["signal_validated"] = True
        return await self.submit(
            order,
            source=pending.source,
            confirmed=True,
            market_context=pending.market_context,
            user_id=pending.user_id,
        )

    async def submit_exit(
        self,
        order_data: Dict[str, Any],
        source: str = "ai",
        market_context: Dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> Dict[str, Any]:
        """Executa somente a redução de uma posição persistida; não abre nova exposição."""
        source = str(source).lower()
        if source == "ai":
            if not bool(getattr(self.settings, "AUTONOMOUS_TRADING_ENABLED", False)):
                return {"status": "rejected", "source": source, "reason": "saída automática não autorizada"}
        elif source == "manual":
            if self.mode != "manual" or not bool(getattr(self.settings, "MANUAL_TRADING_ENABLED", False)):
                return {"status": "rejected", "source": source, "reason": "saída manual não autorizada"}
        else:
            return {"status": "rejected", "source": source, "reason": "source de saída inválido"}
        if self._live_adapter_selected():
            authorization_error = live_submission_block_reason(self.settings)
            if authorization_error:
                return {"status": "rejected", "source": source, "reason": authorization_error}
        if self.risk_ai is None or self.db_manager is None:
            return {"status": "rejected", "source": source, "reason": "validador/persistência de risco indisponível"}
        symbol = self.market_connector.canonical_symbol(str(order_data.get("symbol") or ""))
        try:
            price = float(order_data.get("price", 0.0))
        except (TypeError, ValueError):
            price = 0.0
        positions = self.db_manager.get_open_runtime_positions(self.account_id)
        persisted = next((item for item in positions if self.market_connector.canonical_symbol(item.symbol) == symbol), None)
        if persisted is None:
            return {"status": "rejected", "source": source, "reason": "posição aberta persistida não encontrada; saída bloqueada"}
        persisted_quantity = float(persisted.quantity)
        try:
            requested_quantity = float(order_data.get("quantity") or persisted_quantity)
        except (TypeError, ValueError):
            return {"status": "rejected", "source": source, "reason": "quantidade de saída inválida"}
        order_data["quantity"] = requested_quantity
        order_data["price"] = price
        normalization_error = await self._normalize_order_values(order_data)
        if normalization_error:
            return {"status": "rejected", "source": source, "reason": normalization_error}
        requested_quantity = float(order_data["quantity"])
        price = float(order_data.get("price") or price)
        if requested_quantity <= 0 or requested_quantity > persisted_quantity + 1e-12:
            return {
                "status": "rejected",
                "source": source,
                "reason": f"saída de {requested_quantity} inválida para posição de {persisted_quantity}",
            }
        await self._stamp_quote_observation(order_data)
        position = {
            "symbol": symbol,
            "action": str(persisted.action),
            "quantity": requested_quantity,
            "entry_price": float(persisted.entry_price),
            "exit_reason": str(order_data.get("exit_reason") or "policy"),
        }
        context = dict(market_context or {})
        try:
            context["exchange_balances"] = await self.market_connector.get_account_balance()
        except Exception as exc:
            return {"status": "rejected", "source": source, "reason": f"saldo para validar saída indisponível: {exc}"}
        readiness_error = await self._ensure_execution_ready(source)
        report = self.gates.evaluate_exit(
            order_data,
            source=source,
            mode=self.mode,
            position=position,
            price=price,
            market_context=context,
            reconciliation_error=readiness_error,
        )
        if not report.allowed:
            return {
                "status": "rejected",
                "source": source,
                "reason": report.rejection_reason,
                "failed_gate": report.failed_gate,
                "gate_report": report.as_dict(),
            }
        payload = {
            **(report.risk_validation or {}),
            "client_order_id": order_data.get("client_order_id"),
            "symbol": symbol,
            "action": "sell" if position["action"] == "buy" else "buy",
            "quantity": requested_quantity,
            "price": price,
            "order_type": order_data.get("order_type", "market"),
            "market_type": order_data.get("market_type"),
            "exit_reason": position["exit_reason"],
            "gate_report": report.as_dict(),
        }
        return await self._execute(payload, source, is_exit=True, user_id=user_id)

    async def cancel(self, order_id: str, symbol: str | None = None, *, user_id: str | None = None) -> Dict[str, Any]:
        """Cancela uma ordem existente pelo caminho único do OrderManager."""
        if not bool(getattr(self.market_connector, "is_connected", False)):
            return {"status": "rejected", "reason": "adapter desconectado; cancelamento bloqueado"}
        if user_id is not None and self._order_owners.get(str(order_id)) != str(user_id):
            return {"status": "rejected", "reason": "ordem sem ownership verificável do usuário; cancelamento bloqueado"}
        cancel_method = getattr(self.market_connector, "cancel_order", None)
        if not callable(cancel_method):
            return {"status": "rejected", "reason": "adapter sem capacidade de cancelamento"}
        try:
            result = await cancel_method(str(order_id))
        except Exception as exc:
            return {"status": "error", "order_id": str(order_id), "reason": str(exc)}
        status = str(result.get("status") or "").lower() if isinstance(result, dict) else ""
        if status not in {"canceled", "cancelled", "canceled_by_user", "success"}:
            return {"status": "error", "order_id": str(order_id), "symbol": symbol, "reason": "cancelamento remoto não confirmado", "exchange": result}
        return {"status": "cancelled", "order_id": str(order_id), "symbol": symbol, "exchange": result}

    async def _execute(self, order_data: Dict[str, Any], source: str, *, is_exit: bool = False, user_id: str | None = None) -> Dict[str, Any]:
        # Último gate imediatamente antes do envio; mantém a execução centralizada.
        readiness_error = await self._ensure_execution_ready(source)
        report = self.gates.evaluate_pre_send(
            order_data,
            source=source,
            mode=self.mode,
            reconciliation_error=readiness_error,
            is_exit=is_exit,
        )
        if not report.allowed:
            return {
                "status": "rejected",
                "source": source,
                "order": order_data,
                "reason": report.rejection_reason,
                "failed_gate": report.failed_gate,
                "gate_report": report.as_dict(),
            }
        client_id = order_data.get("client_order_id") or (report.risk_validation or {}).get("client_order_id")
        if not client_id:
            generator = getattr(getattr(self.execution_engine, "reconciler", None), "new_client_order_id", None)
            client_id = (generator(str(order_data.get("symbol")), str(order_data.get("action")))
                         if callable(generator) else f"zia_{secrets.token_urlsafe(12)}")
        order_data = {**order_data, "gate_report": report.as_dict(), "client_order_id": client_id}
        result = await self.execution_engine.execute_order(order_data)
        is_virtual = getattr(self.market_connector, "execution_environment", None) == "simulated"
        if is_virtual:
            result.update(simulated=True, execution_mode="simulated", gate_report=report.as_dict())
        ledger_sync_error = None
        # AccountState is a cash snapshot, never inferred from a replay price.
        # Only the explicit virtual broker may update it through this path.
        if (str(getattr(self.settings, "BINANCE_MODE", "")) == "simulated"
                and is_virtual
                and float(result.get("filled_quantity") or 0.0) > 0
                and self.db_manager is not None
                and callable(getattr(self.market_connector, "get_account_balance", None))
                and callable(getattr(self.db_manager, "create_or_update_account_state", None))):
            try:
                balances = await self.market_connector.get_account_balance()
                cash = float(balances["USDT"])
                if not __import__("math").isfinite(cash) or cash < 0:
                    raise ValueError("virtual_cash_invalid")
                state = self.db_manager.get_account_state(self.account_id)
                self.db_manager.create_or_update_account_state(
                    self.account_id, cash, float(state.initial_capital) if state else cash,
                )
                result["ledger_cash_synced"] = True
            except Exception as exc:
                # Do not roll back an already confirmed virtual fill; report the
                # inconsistency so subsequent entries remain blocked by G12.
                ledger_sync_error = str(exc)
                result["ledger_sync_error"] = ledger_sync_error
        if user_id is not None and str(result.get("status") or "").lower() in {"open", "pending", "partially_filled"}:
            identity = result.get("order_id") or result.get("client_order_id")
            if identity:
                self._order_owners[str(identity)] = str(user_id)
        result.setdefault("client_order_id", order_data["client_order_id"])
        return {"status": result.get("status", "error"), "source": source, "order": order_data, "execution": result, **({"ledger_sync_error": ledger_sync_error} if ledger_sync_error else {})}


# B18: observabilidade não intrusiva do ciclo de vida (não altera decisões/execução).
def _b18_lifecycle_observer(action: str):
    import functools

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(self, *args, **kwargs):
            result = await fn(self, *args, **kwargs)
            try:
                from monitoring.metrics import record_order_lifecycle

                record_order_lifecycle(action, result)
            except Exception:  # métricas nunca bloqueiam negociação
                pass
            return result

        return wrapper

    return decorator


for _method, _action in (
    ("submit", "submit"),
    ("submit_exit", "submit_exit"),
    ("confirm", "confirm"),
    ("cancel", "cancel"),
):
    setattr(OrderManager, _method, _b18_lifecycle_observer(_action)(getattr(OrderManager, _method)))

"""Reconciliação e idempotência para execução segura de ordens."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from typing import Any, Awaitable, Callable, Dict, Iterable, Optional

from infra.intent_identity import assert_same_intent, IntentIdempotencyConflict
from monitoring.metrics import RECONCILIATION_DIVERGENCE

logger = logging.getLogger(__name__)


class ReconciliationError(RuntimeError):
    """Falha em uma reconciliação que não deve ser ignorada."""


class OrderReconciler:
    """Mantém a intenção local consistente com a exchange.

    O retry só é considerado seguro quando o adapter preserva ``client_order_id``
    e o mesmo identificador é reutilizado em todas as tentativas. O reconciler
    nunca presume que uma falha de transporte significa que a exchange não recebeu
    a ordem; por isso, consulta a intenção e a ordem aberta antes de tentar de novo.
    """

    TERMINAL_STATUSES = {"filled", "canceled", "cancelled", "rejected", "expired", "failed"}

    def __init__(
        self,
        db_manager: Any,
        exchange_connector: Any,
        redis_cache: Any | None = None,
        account_id: str = "default_account",
        max_attempts: int = 3,
        base_delay_seconds: float = 0.25,
        max_delay_seconds: float = 4.0,
    ) -> None:
        self.db_manager = db_manager
        self.exchange_connector = exchange_connector
        self.redis_cache = redis_cache
        self.account_id = account_id
        self.max_attempts = max(1, int(max_attempts))
        self.base_delay_seconds = max(0.0, float(base_delay_seconds))
        self.max_delay_seconds = max(self.base_delay_seconds, float(max_delay_seconds))

    @staticmethod
    def new_client_order_id(symbol: str, action: str) -> str:
        prefix = hashlib.sha1(f"{symbol}:{action}".encode("utf-8")).hexdigest()[:8]
        return f"zia_{prefix}_{uuid.uuid4().hex[:18]}"

    def reserve(self, order_data: Dict[str, Any], client_order_id: str | None = None) -> Dict[str, Any]:
        client_id = client_order_id or str(order_data.get("client_order_id") or self.new_client_order_id(order_data["symbol"], order_data["action"]))
        reserved = self.db_manager.reserve_order_intent(self.account_id, client_id, {**order_data, "client_order_id": client_id})
        assert_same_intent(reserved, self.account_id, order_data)
        return {**order_data, "client_order_id": client_id, "intent": reserved}

    async def _cached_intent(self, client_order_id: str) -> Optional[Dict[str, Any]]:
        if self.redis_cache is None:
            return None
        try:
            value = await self.redis_cache.get_state(f"order_intent_{client_order_id}")
            return value if isinstance(value, dict) else None
        except Exception:
            return None

    async def _cache_intent(self, intent: Dict[str, Any]) -> None:
        if self.redis_cache is None:
            return
        try:
            await self.redis_cache.set_state(f"order_intent_{intent['client_order_id']}", intent)
        except Exception:
            logger.warning("Não foi possível cachear a intenção %s", intent.get("client_order_id"))

    async def _remote_intent(
        self,
        client_order_id: str,
        symbol: str | None = None,
        remote_orders: list[Dict[str, Any]] | None = None,
    ) -> Optional[Dict[str, Any]]:
        lookup = getattr(self.exchange_connector, "get_order_by_client_order_id", None)
        if lookup is not None and symbol:
            try:
                item = await lookup(client_order_id, symbol)
                if isinstance(item, dict) and item:
                    remote_client_id = item.get("client_order_id")
                    if remote_client_id is None or str(remote_client_id) == client_order_id:
                        return {**item, "client_order_id": client_order_id}
                    logger.warning("A consulta por clientOrderId %s devolveu uma ordem divergente (%s)", client_order_id, remote_client_id)
            except Exception as exc:
                logger.warning("Não foi possível consultar a ordem remota %s por clientOrderId: %s", client_order_id, exc)
        open_orders = remote_orders
        if open_orders is None:
            try:
                open_orders = await self._call_optional("get_open_orders", [])
            except Exception as exc:
                logger.warning("Não foi possível consultar ordem remota %s após falha: %s", client_order_id, exc)
                return None
        for item in open_orders or []:
            if isinstance(item, dict) and str(item.get("client_order_id") or "") == client_order_id:
                return dict(item)
        return None

    @staticmethod
    def _remote_status(remote: Dict[str, Any]) -> str:
        status = str(remote.get("exchange_status") or remote.get("status") or "").strip().lower()
        aliases = {
            "new": "open",
            "pending_new": "pending",
            "partially filled": "partially_filled",
            "partially-filled": "partially_filled",
            "partiallyfilled": "partially_filled",
            "cancelled": "canceled",
            "expired_in_match": "expired",
        }
        normalized = aliases.get(status, status)
        raw = remote.get("raw") if isinstance(remote.get("raw"), dict) else {}
        try:
            filled = float(remote.get("filled_quantity") or remote.get("executed_qty") or 0.0)
        except (TypeError, ValueError):
            return "unknown"
        requested_value = remote.get("requested_quantity") or remote.get("quantity") or raw.get("origQty") or raw.get("orig_qty")
        try:
            requested = float(requested_value) if requested_value is not None else 0.0
        except (TypeError, ValueError):
            requested = 0.0
        tolerance = max(abs(requested) * 1e-9, 1e-12)
        if normalized in {"success", "filled"}:
            if filled <= 0:
                return "open" if normalized == "success" else "unknown"
            if requested > 0 and filled + tolerance < requested:
                return "partially_filled"
            return "filled"
        if normalized in {"canceled", "expired", "rejected"} and filled > 0:
            if requested > 0 and filled + tolerance >= requested:
                return "filled"
            return "partially_filled"
        known_statuses = {"submitted", "pending", "open", "partially_filled", "filled", *OrderReconciler.TERMINAL_STATUSES}
        return normalized if normalized in known_statuses else "unknown"

    async def _persist_remote_intent(self, client_order_id: str, remote: Dict[str, Any], attempts: int) -> Optional[Dict[str, Any]]:
        status = self._remote_status(remote)
        if status == "unknown":
            logger.warning("Estado remoto desconhecido para intent %s; mantendo recuperação pendente", client_order_id)
            return None
        exchange_id = remote.get("order_id") or remote.get("exchange_order_id")
        intent = self.db_manager.update_order_intent(
            client_order_id,
            status=status,
            exchange_order_id=str(exchange_id) if exchange_id is not None else None,
            attempts=attempts,
            last_error=None,
            payload_json=remote,
        )
        await self._cache_intent(intent or {"client_order_id": client_order_id, "status": status, **remote})
        return intent

    async def submit_with_retry(
        self,
        order_data: Dict[str, Any],
        send: Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]],
        client_order_id: str | None = None,
    ) -> Dict[str, Any]:
        """Envia uma intenção com o mesmo clientOrderId e backoff exponencial."""
        try:
            prepared = self.reserve(order_data, client_order_id)
        except IntentIdempotencyConflict:
            return {"status": "idempotency_conflict", "reason": "client_order_id já reservado para conta/parâmetros diferentes"}
        client_id = prepared["client_order_id"]
        existing = self.db_manager.get_order_intent(client_id) or await self._cached_intent(client_id)
        existing_status = str(existing.get("status") or "").lower() if existing else ""
        if existing_status in {"submitted", "partially_filled", "pending", "open"}:
            remote = await self._remote_intent(client_id, str(existing.get("symbol") or order_data["symbol"]))
            if remote is None:
                return {
                    "status": "recovery_pending",
                    "client_order_id": client_id,
                    "reason": "intent já submetida; a exchange não confirmou o estado, nenhum reenvio foi feito",
                    "intent": existing,
                }
            intent = await self._persist_remote_intent(client_id, remote, int(existing.get("attempts") or 0))
            if intent is None:
                return {
                    "status": "recovery_pending",
                    "client_order_id": client_id,
                    "reason": "resposta remota sem status conhecido; nenhum reenvio foi feito",
                    "intent": existing,
                }
            return {**remote, "status": "idempotent_recovered", "client_order_id": client_id, "intent": intent}
        if existing_status == "filled":
            return {"status": "idempotent_reuse", "client_order_id": client_id, "intent": existing}
        if existing_status in self.TERMINAL_STATUSES:
            return {
                "status": existing_status,
                "client_order_id": client_id,
                "reason": "intenção terminal sem fill confirmado; reenvio bloqueado",
                "intent": existing,
            }

        last_error = "falha desconhecida"
        for attempt in range(1, self.max_attempts + 1):
            self.db_manager.update_order_intent(client_id, status="submitted", attempts=attempt, last_error=None)
            try:
                result = await send({**prepared, "client_order_id": client_id})
                result = dict(result or {})
                status = str(result.get("status", "error")).lower()
                if status in {"success", "filled", "partially_filled", "pending", "open", "canceled", "cancelled", "rejected", "expired", "failed"}:
                    exchange_id = result.get("order_id") or result.get("exchange_order_id")
                    intent_status = status
                    returned_status = status
                    if status == "success":
                        try:
                            filled = float(result.get("filled_quantity") or result.get("executed_qty") or 0.0)
                            requested = float(result.get("quantity") or order_data.get("quantity") or 0.0)
                        except (TypeError, ValueError):
                            filled = requested = 0.0
                        tolerance = max(abs(requested) * 1e-9, 1e-12)
                        if filled <= 0:
                            intent_status = returned_status = "pending"
                        elif requested > 0 and filled + tolerance < requested:
                            intent_status = returned_status = "partially_filled"
                        else:
                            intent_status = "filled"
                    elif status == "filled":
                        try:
                            filled = float(result.get("filled_quantity") or result.get("executed_qty") or 0.0)
                            requested = float(result.get("quantity") or order_data.get("quantity") or 0.0)
                        except (TypeError, ValueError):
                            filled = requested = 0.0
                        tolerance = max(abs(requested) * 1e-9, 1e-12)
                        if filled <= 0:
                            intent_status = returned_status = "pending"
                        elif requested > 0 and filled + tolerance < requested:
                            intent_status = returned_status = "partially_filled"
                    elif status in {"canceled", "cancelled", "rejected", "expired", "failed"}:
                        try:
                            filled = float(result.get("filled_quantity") or result.get("executed_qty") or 0.0)
                        except (TypeError, ValueError):
                            filled = 0.0
                        if filled > 0:
                            intent_status = returned_status = "partially_filled"
                    intent = self.db_manager.update_order_intent(
                        client_id,
                        status=intent_status,
                        exchange_order_id=str(exchange_id) if exchange_id is not None else None,
                        attempts=attempt,
                        payload_json=result,
                    )
                    await self._cache_intent(intent or {"client_order_id": client_id, "status": intent_status, **result})
                    return {**result, "status": returned_status, "client_order_id": client_id, "intent": intent}
                if status == "unknown":
                    remote = await self._remote_intent(client_id, str(prepared.get("symbol") or ""))
                    if remote is not None:
                        intent = await self._persist_remote_intent(client_id, remote, attempt)
                        if intent is not None:
                            return {**remote, "status": "idempotent_recovered", "client_order_id": client_id, "intent": intent}
                    last_error = str(result.get("reason") or "adapter retornou status desconhecido")
                    intent = self.db_manager.update_order_intent(
                        client_id,
                        status="submitted",
                        attempts=attempt,
                        last_error=last_error,
                        payload_json=result,
                    )
                    await self._cache_intent(intent or {"client_order_id": client_id, "status": "submitted", "last_error": last_error})
                    return {
                        "status": "recovery_pending",
                        "client_order_id": client_id,
                        "reason": "status do adapter desconhecido; retry suspenso até reconciliação idempotente",
                        "attempts": attempt,
                        "intent": intent,
                    }
                last_error = str(result.get("reason") or result.get("error") or "adapter rejeitou a ordem")
            except Exception as exc:
                last_error = str(exc)
                logger.warning("Falha no envio idempotente %s tentativa %d/%d: %s", client_id, attempt, self.max_attempts, exc)
                remote = await self._remote_intent(client_id, str(prepared.get("symbol") or ""))
                if remote is not None:
                    intent = await self._persist_remote_intent(client_id, remote, attempt)
                    if intent is not None:
                        return {**remote, "status": "idempotent_recovered", "client_order_id": client_id, "intent": intent}
                intent = self.db_manager.update_order_intent(
                    client_id,
                    status="submitted",
                    attempts=attempt,
                    last_error=last_error,
                )
                await self._cache_intent(intent or {"client_order_id": client_id, "status": "submitted", "last_error": last_error})
                return {
                    "status": "recovery_pending",
                    "client_order_id": client_id,
                    "reason": "estado remoto inconclusivo após falha de transporte; retry automático suspenso para evitar duplicidade",
                    "attempts": attempt,
                    "intent": intent,
                }
            self.db_manager.update_order_intent(client_id, status="retrying" if attempt < self.max_attempts else "failed", attempts=attempt, last_error=last_error)
            if attempt < self.max_attempts:
                await asyncio.sleep(min(self.max_delay_seconds, self.base_delay_seconds * (2 ** (attempt - 1))))
        return {"status": "error", "client_order_id": client_id, "reason": last_error, "attempts": self.max_attempts}

    async def _call_optional(self, name: str, default: Any) -> Any:
        method = getattr(self.exchange_connector, name, None)
        if method is None:
            return default
        value = await method()
        return value

    async def reconcile(self) -> Dict[str, Any]:
        """Compara ordens abertas e posições remotas com o estado persistido."""
        try:
            remote_orders = await self._call_optional("get_open_orders", [])
            remote_positions = await self._call_optional("get_positions", [])
            if not isinstance(remote_orders, list):
                remote_orders = list(remote_orders or [])
            if not isinstance(remote_positions, list):
                remote_positions = list(remote_positions or [])
            local_intents = self.db_manager.list_open_order_intents(self.account_id)
            recovered_intents = []
            recovery_pending = []
            for intent in local_intents:
                client_order_id = str(intent.get("client_order_id") or "")
                if not client_order_id:
                    continue
                remote = await self._remote_intent(
                    client_order_id,
                    str(intent.get("symbol") or ""),
                    remote_orders=remote_orders,
                )
                if remote is None:
                    recovery_pending.append(client_order_id)
                    continue
                updated = await self._persist_remote_intent(
                    client_order_id,
                    remote,
                    int(intent.get("attempts") or 0),
                )
                if updated is None:
                    recovery_pending.append(client_order_id)
                    continue
                intent.update(updated)
                recovered_intents.append({
                    "client_order_id": client_order_id,
                    "status": updated.get("status"),
                    "exchange_order_id": updated.get("exchange_order_id"),
                })
            open_statuses = {"reserved", "submitted", "pending", "open", "partially_filled"}
            local_intents = [item for item in local_intents if str(item.get("status") or "").lower() in open_statuses]
            unresolved_intents = sorted(str(item.get("client_order_id")) for item in local_intents if item.get("client_order_id"))
            local_positions = self.db_manager.get_open_runtime_positions(self.account_id)
            remote_ids = {str(item.get("client_order_id")) for item in remote_orders if item.get("client_order_id")}
            local_ids = {str(item.get("client_order_id")) for item in local_intents if item.get("client_order_id")}
            # B11: stop/alvo são ordens remotas legítimas, persistidas em
            # protection_orders. Sem reconhecê-las, o reconciler as trataria
            # como ordens não rastreadas e bloquearia saídas legítimas.
            protection_orders = self.db_manager.list_active_protection_orders(self.account_id)
            protection_ids = {
                str(item.get("client_order_id"))
                for item in protection_orders
                if item.get("client_order_id")
            }
            local_ids.update(protection_ids)
            payload = {
                "open_orders_count": len(remote_orders),
                "positions_count": len(remote_positions),
                "remote_orders": remote_orders,
                "remote_positions": remote_positions,
                "protection_client_order_ids": sorted(protection_ids),
                "untracked_remote_client_order_ids": sorted(remote_ids - local_ids),
                # Proteções são ordens remotas legítimas, mas não são intents
                # comuns: nem todo adapter as devolve em get_open_orders. Elas
                # não podem gerar falso "intent local sem ordem remota".
                "local_intents_without_remote_order": sorted((local_ids - protection_ids) - remote_ids),
                "recovered_order_intents": recovered_intents,
                "order_intents_recovery_pending": sorted(recovery_pending),
                "unresolved_order_intents": unresolved_intents,
                "local_positions": [self._position_dict(row) for row in local_positions],
            }
            manager = getattr(self, "position_manager", None)
            if manager is not None and callable(getattr(self.db_manager, "get_open_position_ledger", None)):
                try:
                    balances = await self._call_optional("get_account_balance", None)
                    if not isinstance(balances, dict):
                        payload["ledger_reconciliation"] = {"status": "unverified", "reason": "saldos de exchange indisponíveis"}
                    else:
                        payload["ledger_reconciliation"] = manager.reconcile_with_balances(balances)
                except Exception as exc:
                    payload["ledger_reconciliation"] = {"status": "unverified", "reason": str(exc)}
                if payload["ledger_reconciliation"].get("status") != "ok":
                    payload["ledger_blocking"] = True
            status = "ok" if not (
                payload["untracked_remote_client_order_ids"]
                or payload["local_intents_without_remote_order"]
                or payload["order_intents_recovery_pending"]
                or payload["unresolved_order_intents"]
                or payload.get("ledger_blocking")
            ) else "attention"
            if status != "ok":
                RECONCILIATION_DIVERGENCE.inc()
            snapshot = self.db_manager.create_reconciliation_snapshot(self.account_id, status, payload)
            return {"status": status, **snapshot}
        except Exception as exc:
            self.db_manager.create_reconciliation_snapshot(self.account_id, "error", {"error": str(exc)})
            raise ReconciliationError(str(exc)) from exc

    @staticmethod
    def _position_dict(position: Any) -> Dict[str, Any]:
        return {
            "symbol": getattr(position, "symbol", None),
            "action": getattr(position, "action", None),
            "quantity": float(getattr(position, "quantity", 0.0) or 0.0),
            "entry_price": float(getattr(position, "entry_price", 0.0) or 0.0),
            "order_id": getattr(position, "order_id", None),
        }

    async def sync_positions(self) -> Dict[str, Any]:
        """Calcula a diferença entre posições esperadas e posições informadas."""
        remote = await self._call_optional("get_positions", [])
        remote = list(remote or []) if isinstance(remote, Iterable) else []
        local = self.db_manager.get_open_runtime_positions(self.account_id)
        local_by_symbol = {str(row.symbol): self._position_dict(row) for row in local}
        remote_by_symbol = {str(row.get("symbol")): dict(row) for row in remote if isinstance(row, dict) and row.get("symbol")}
        symbols = sorted(set(local_by_symbol) | set(remote_by_symbol))
        differences = []
        for symbol in symbols:
            expected = local_by_symbol.get(symbol, {})
            observed = remote_by_symbol.get(symbol, {})
            if abs(float(expected.get("quantity", 0.0)) - float(observed.get("quantity", 0.0))) > 1e-12 or expected.get("action") != observed.get("action"):
                differences.append({"symbol": symbol, "expected": expected, "observed": observed})
        status = "ok" if not differences else "attention"
        payload = {"positions_count": len(remote_by_symbol), "open_orders_count": 0, "expected": local_by_symbol, "observed": remote_by_symbol, "differences": differences}
        self.db_manager.create_reconciliation_snapshot(self.account_id, status, payload)
        return {"status": status, **payload}

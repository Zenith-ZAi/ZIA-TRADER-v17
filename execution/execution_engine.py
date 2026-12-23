import logging
from typing import Any, Dict, Optional

from config.settings import Settings
from database import ExecutionControlV1, MarketType
from infra.redis_cache import RedisCache
from execution.exchange_connector import ExchangeConnector
from core.reconciliation import OrderReconciler
from execution.oco_manager import OCOManager
from execution.position_manager import PositionManager

logger = logging.getLogger(__name__)


class ExecutionEngine:
    """Motor de execução de ordens para interagir com exchanges.

    Após uma entrada preenchida, mantém um estado rico no cache e uma posição
    auditável no banco. Após uma saída, remove o cache e fecha a posição aberta.
    A persistência é best-effort: uma falha de banco não transforma uma ordem já
    preenchida em uma ordem ficticiamente rejeitada.
    """

    def __init__(
        self,
        settings: Settings,
        exchange_connector: ExchangeConnector,
        redis_cache: RedisCache,
        db_manager: Any | None = None,
        account_id: str = "default_account",
    ):
        self.settings = settings
        self.exchange_connector = exchange_connector
        self.redis_cache = redis_cache
        self.db_manager = db_manager
        self.account_id = account_id
        self.position_manager = PositionManager(db_manager, account_id) if db_manager is not None else None
        self.is_connected = True  # Assume connected via ExchangeConnector
        self.reconciler = None
        if self.db_manager is not None and hasattr(self.db_manager, "reserve_order_intent"):
            self.reconciler = OrderReconciler(
                self.db_manager,
                self.exchange_connector,
                self.redis_cache,
                account_id=self.account_id,
                max_attempts=int(getattr(settings, "RECONCILIATION_MAX_ATTEMPTS", 3)),
                base_delay_seconds=float(getattr(settings, "RECONCILIATION_BASE_DELAY_SECONDS", 0.25)),
                max_delay_seconds=float(getattr(settings, "RECONCILIATION_MAX_DELAY_SECONDS", 4.0)),
            )
            self.reconciler.position_manager = self.position_manager
        self.oco_manager = OCOManager(self.exchange_connector, self.db_manager, self.account_id) if bool(getattr(settings, "OCO_ENABLED", False)) and hasattr(self.exchange_connector, "place_protection_order") else None

    @staticmethod
    def _market_type(order_data: Dict[str, Any]) -> MarketType:
        raw_market_type = order_data.get("market_type", MarketType.CRYPTO)
        if isinstance(raw_market_type, MarketType):
            return raw_market_type
        try:
            return MarketType(str(raw_market_type).lower())
        except ValueError:
            return MarketType.CRYPTO

    async def _persist_entry(
        self,
        order_data: Dict[str, Any],
        order_id: str,
        filled_price: float,
        filled_quantity: float,
        commission: float = 0.0,
        fill_id: str | None = None,
    ) -> Dict[str, Any] | None:
        symbol = str(order_data["symbol"])
        outcome = None
        if self.position_manager is not None:
            outcome = self.position_manager.apply_fill(
                symbol=symbol,
                action=str(order_data["action"]).lower(),
                quantity=filled_quantity,
                price=filled_price,
                fee=commission,
                order_id=order_id,
                client_order_id=order_data.get("client_order_id"),
                stop_loss=order_data.get("stop_loss"),
                take_profit=order_data.get("take_profit"),
                breakeven_trigger=order_data.get("breakeven_trigger"),
                source=str(order_data.get("source") or "exchange"),
                fill_id=fill_id,
            )
        position_state = {
            "symbol": symbol,
            "action": str(order_data["action"]).lower(),
            "quantity": float(outcome["remaining_quantity"]) if outcome else filled_quantity,
            "entry_price": float(outcome["average_entry_price"]) if outcome else filled_price,
            "stop_loss": order_data.get("stop_loss"),
            "take_profit": order_data.get("take_profit"),
            "breakeven_trigger": order_data.get("breakeven_trigger"),
            "status": "open",
            "order_id": order_id,
        }
        try:
            await self.redis_cache.set_state(f"position_{symbol}", position_state)
        except Exception as exc:  # cache é acelerador; ledger é a fonte de verdade
            logger.warning("Falha ao atualizar cache da posição %s após fill: %s", symbol, exc)
        if self.db_manager is not None:
            try:
                self.db_manager.upsert_runtime_position(self.account_id, position_state)
                existing = next(
                    (item for item in self.db_manager.get_open_positions(self.account_id) if item.symbol == symbol),
                    None,
                )
                if existing is None:
                    self.db_manager.create_position(
                        self.account_id,
                        symbol,
                        self._market_type(order_data),
                        position_state["quantity"],
                        position_state["entry_price"],
                        filled_price,
                    )
                else:
                    self.db_manager.update_position(
                        existing.id,
                        filled_price,
                        0.0,
                        float(existing.realized_pnl or 0.0),
                        True,
                    )
                    existing.quantity = position_state["quantity"]
                    existing.entry_price = position_state["entry_price"]
                    session = self.db_manager.SessionLocal()
                    try:
                        session.merge(existing)
                        session.commit()
                    finally:
                        session.close()
            except Exception as exc:
                logger.error("Falha ao persistir posição preenchida de %s: %s", symbol, exc)
        return outcome

    def _seed_ledger_from_legacy(self, symbol: str, exit_action: str) -> None:
        """Migra uma posição legada para o ledger antes da primeira saída B5."""
        if self.position_manager is None or self.position_manager.open_positions():
            return
        if self.db_manager is None:
            return
        runtime = next(
            (row for row in self.db_manager.get_open_runtime_positions(self.account_id) if row.symbol == symbol),
            None,
        )
        legacy = next(
            (row for row in self.db_manager.get_open_positions(self.account_id) if row.symbol == symbol),
            None,
        )
        source = runtime or legacy
        if source is None:
            return
        quantity = float(getattr(source, "quantity", 0.0) or 0.0)
        entry_price = float(getattr(source, "entry_price", 0.0) or 0.0)
        if quantity <= 0 or entry_price <= 0:
            return
        entry_action = "buy" if str(exit_action).lower() == "sell" else "sell"
        self.position_manager.apply_fill(
            symbol=symbol,
            action=entry_action,
            quantity=quantity,
            price=entry_price,
            fee=0.0,
            order_id=f"legacy-seed:{symbol}",
            source="legacy_seed",
        )

    async def _persist_exit(
        self,
        symbol: str,
        order_id: str,
        filled_price: float,
        filled_quantity: float,
        commission: float = 0.0,
        action: str | None = None,
        fill_id: str | None = None,
    ) -> Dict[str, Any] | None:
        exit_action = str(action or ("sell" if filled_quantity > 0 else "")).lower()
        self._seed_ledger_from_legacy(symbol, exit_action)
        outcome = None
        if self.position_manager is not None:
            outcome = self.position_manager.apply_fill(
                symbol=symbol,
                action=exit_action,
                quantity=filled_quantity,
                price=filled_price,
                fee=commission,
                order_id=order_id,
                source="exchange",
                fill_id=fill_id,
            )
        remaining = float(outcome["remaining_quantity"]) if outcome else 0.0
        if remaining > 1e-9:
            try:
                state = await self.redis_cache.get_state(f"position_{symbol}") or {}
            except Exception as exc:
                logger.warning("Falha ao ler cache da posição %s: %s", symbol, exc)
                state = {}
            state.update({
                "symbol": symbol,
                "quantity": remaining,
                "entry_price": float(outcome["average_entry_price"]) if outcome else state.get("entry_price"),
                "status": "open",
            })
            try:
                await self.redis_cache.set_state(f"position_{symbol}", state)
            except Exception as exc:
                logger.warning("Falha ao atualizar cache da saída %s: %s", symbol, exc)
            if self.db_manager is not None:
                try:
                    self.db_manager.upsert_runtime_position(self.account_id, state)
                    legacy = next(
                        (row for row in self.db_manager.get_open_positions(self.account_id) if row.symbol == symbol),
                        None,
                    )
                    if legacy is not None:
                        session = self.db_manager.SessionLocal()
                        try:
                            merged = session.merge(legacy)
                            merged.quantity = remaining
                            merged.current_price = filled_price
                            session.commit()
                        finally:
                            session.close()
                except Exception as exc:
                    logger.error("Falha ao reduzir posição persistida de %s: %s", symbol, exc)
            return outcome
        try:
            await self.redis_cache.delete_state(f"position_{symbol}")
        except Exception as exc:
            logger.warning("Falha ao remover cache da posição %s: %s", symbol, exc)
        if self.db_manager is not None:
            try:
                self.db_manager.close_runtime_position(self.account_id, symbol)
                self.db_manager.close_position(self.account_id, symbol)
            except Exception as exc:
                logger.error("Falha ao fechar posição persistida de %s: %s", symbol, exc)
        return outcome

    async def _cancel_protection_after_exit(self, symbol: str) -> Dict[str, Any] | None:
        """Remove stops/alvos remanescentes depois de uma saída preenchida.

        Uma proteção órfã continuaria aberta na exchange e poderia abrir uma
        posição oposta não intencional. A falha de cancelamento é reportada,
        mas não converte um fill já confirmado em rejeição fictícia.
        """
        if self.oco_manager is None:
            return None
        try:
            return await self.oco_manager.cancel_for_symbol(str(symbol))
        except Exception as exc:  # noqa: BLE001 - cancelamento é pós-fill
            logger.error("Falha ao cancelar proteções de %s após saída: %s", symbol, exc)
            return {"symbol": symbol, "status": "error", "reason": str(exc)}

    def _emergency_block_reason(self) -> Optional[str]:
        """Kill switch global/por conta aplicado a qualquer ambiente de ordens.

        Leitura de banco falha fechada. Sem fábrica de sessão (dublês de teste),
        apenas o flag de configuração é considerado.
        """
        if bool(getattr(self.settings, "EXECUTION_EMERGENCY_DISABLE", False)):
            return "EXECUTION_EMERGENCY_DISABLE ativo"
        session_factory = getattr(self.db_manager, "SessionLocal", None)
        if session_factory is None:
            return None
        try:
            with session_factory() as session:
                scopes = ["global"]
                if self.account_id:
                    scopes.append(f"user:{self.account_id}")
                rows = session.query(ExecutionControlV1).filter(
                    ExecutionControlV1.scope_key.in_(scopes)
                ).all()
                for row in rows:
                    if bool(row.emergency_disabled):
                        return f"desligamento emergencial ativo ({row.scope_key})"
        except Exception as exc:  # noqa: BLE001
            logger.error("Falha ao verificar kill switch; bloqueando execução: %s", exc)
            return "kill switch indisponível; execução bloqueada (fail-closed)"
        return None

    async def execute_order(self, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """Executa uma ordem de mercado ou limite na exchange."""
        symbol = order_data.get("symbol")
        action = order_data.get("action")
        quantity = order_data.get("quantity", 0.0)

        if not symbol or not action or quantity <= 0:
            return {"status": "error", "reason": "Dados de ordem inválidos."}

        emergency_reason = self._emergency_block_reason()
        if emergency_reason:
            return {"status": "blocked", "reason": emergency_reason}

        client_order_id = str(order_data.get("client_order_id") or "")
        if not client_order_id and self.reconciler is not None:
            client_order_id = self.reconciler.new_client_order_id(str(symbol), str(action))
            order_data = {**order_data, "client_order_id": client_order_id}

        async def send(prepared: Dict[str, Any]) -> Dict[str, Any]:
            return await self.exchange_connector.place_order(
                symbol,
                action,
                str(order_data.get("order_type") or "market").lower(),
                quantity,
                order_data.get("price"),
                client_order_id=prepared.get("client_order_id"),
            )

        try:
            if self.reconciler is not None:
                order_result = await self.reconciler.submit_with_retry(order_data, send, client_order_id=client_order_id or None)
                if order_result.get("status") == "idempotent_reuse":
                    return {"status": "success", "client_order_id": client_order_id, **order_result}
            else:
                order_result = await send({"client_order_id": client_order_id})
            status = str(order_result.get("status", "")).lower()
            intent_status = str((order_result.get("intent") or {}).get("status", "")).lower()
            if status == "idempotent_recovered":
                if intent_status != "filled":
                    status = intent_status if intent_status in {"open", "pending", "partially_filled"} else "recovery_pending"
                    return {
                        "status": status,
                        "order_id": order_result.get("order_id"),
                        "client_order_id": client_order_id,
                        "symbol": symbol,
                        "action": action,
                        "quantity": quantity,
                        "filled_quantity": float(order_result.get("filled_quantity") or 0.0),
                        "reason": "ordem recuperada sem confirmação de fill completo; posição local não foi alterada",
                    }
                status = "filled"
            if status in {"failed", "error", "rejected", "canceled", "cancelled", "expired"}:
                raise Exception(order_result.get("error") or order_result.get("reason") or "ordem rejeitada")
            filled_quantity = float(order_result.get("filled_quantity") or 0.0)
            normalized_quantity = float(order_result.get("quantity") or quantity)
            if status in {"open", "pending", "partially_filled", "recovery_pending", "unknown"}:
                persisted = None
                if status == "partially_filled" and filled_quantity > 0:
                    fill_price = float(order_result.get("filled_price") or order_data.get("price") or 0.0)
                    if order_data.get("exit_reason"):
                        persisted = await self._persist_exit(
                            str(symbol),
                            str(order_result.get("order_id") or ""),
                            fill_price,
                            filled_quantity,
                            float(order_result.get("commission") or 0.0),
                            fill_id=order_result.get("fill_id"),
                            action=str(action).lower(),
                        )
                    else:
                        persisted = await self._persist_entry(
                            order_data,
                            str(order_result.get("order_id") or ""),
                            fill_price,
                            filled_quantity,
                            float(order_result.get("commission") or 0.0),
                            fill_id=order_result.get("fill_id"),
                        )
                protection_cancel = None
                if order_data.get("exit_reason") and filled_quantity > 0:
                    remaining = persisted["remaining_quantity"] if persisted else 0.0
                    protection_cancel = await self._rebalance_protection_after_exit(str(symbol), remaining)
                return {
                    "status": "partially_filled" if filled_quantity > 0 else "pending",
                    "order_id": order_result.get("order_id"),
                    "client_order_id": client_order_id,
                    "symbol": symbol,
                    "action": action,
                    "quantity": normalized_quantity,
                    "filled_quantity": filled_quantity,
                    "filled_price": float(order_result.get("filled_price") or order_data.get("price") or 0.0),
                    "commission": float(order_result.get("commission") or 0.0),
                    "position": persisted,
                    **({"protection_cancel": protection_cancel} if protection_cancel is not None else {}),
                    "reason": "resposta success não confirma o preenchimento integral; posição local reflete o fill parcial",
                }
            if status not in {"success", "filled"}:
                return {
                    "status": "recovery_pending",
                    "order_id": order_result.get("order_id"),
                    "client_order_id": client_order_id,
                    "symbol": symbol,
                    "action": action,
                    "quantity": quantity,
                    "filled_quantity": filled_quantity,
                    "reason": f"status de execução não reconhecido ({status or 'ausente'}); posição local não foi alterada",
                }
            order_id = order_result["order_id"]
            filled_price = float(order_result.get("filled_price") or order_data.get("price") or 0.0)
            if filled_quantity + max(abs(float(normalized_quantity)) * 1e-9, 1e-12) < float(normalized_quantity):
                persisted = None
                if filled_quantity > 0:
                    if order_data.get("exit_reason"):
                        persisted = await self._persist_exit(
                            str(symbol),
                            str(order_id),
                            filled_price,
                            filled_quantity,
                            float(order_result.get("commission") or 0.0),
                            fill_id=order_result.get("fill_id"),
                            action=str(action).lower(),
                        )
                    else:
                        persisted = await self._persist_entry(
                            order_data,
                            str(order_id),
                            filled_price,
                            filled_quantity,
                            float(order_result.get("commission") or 0.0),
                            fill_id=order_result.get("fill_id"),
                        )
                return {
                    "status": "partially_filled" if filled_quantity > 0 else "recovery_pending",
                    "order_id": order_id,
                    "client_order_id": client_order_id,
                    "symbol": symbol,
                    "action": action,
                    "quantity": normalized_quantity,
                    "filled_quantity": filled_quantity,
                    "filled_price": float(order_result.get("filled_price") or order_data.get("price") or 0.0),
                    "commission": float(order_result.get("commission") or 0.0),
                    "position": persisted,
                    "reason": "resposta success não confirma o preenchimento integral; posição local reflete o fill parcial",
                }
            if filled_price <= 0 or filled_quantity <= 0:
                return {"status": "error", "reason": "Execução sem preço ou quantidade preenchida válida."}

            protection_result = None
            protection_cancel = None
            if order_data.get("exit_reason"):
                await self._persist_exit(
                    str(symbol),
                    str(order_id),
                    filled_price,
                    filled_quantity,
                    float(order_result.get("commission") or 0.0),
                    action=str(action).lower(),
                )
                protection_cancel = await self._cancel_protection_after_exit(str(symbol))
            else:
                await self._persist_entry(
                    order_data,
                    order_id,
                    filled_price,
                    filled_quantity,
                    float(order_result.get("commission") or 0.0),
                    fill_id=order_result.get("fill_id"),
                )
                if self.oco_manager is not None and bool(getattr(self.settings, "OCO_ENABLED", False)):
                    stop_loss = order_data.get("stop_loss")
                    take_profit = order_data.get("take_profit")
                    if stop_loss and take_profit:
                        protection_result = await self.oco_manager.attach_protection(
                            {**order_data, **order_result, "client_order_id": client_order_id or order_result.get("client_order_id")},
                            float(stop_loss),
                            float(take_profit),
                        )
                        order_result = {**order_result, "protection": protection_result}

            return {
                "status": "success",
                "order_id": order_id,
                "symbol": symbol,
                "action": action,
                "quantity": quantity,
                "filled_price": filled_price,
                "filled_quantity": filled_quantity,
                "commission": order_result.get("commission", 0.0),
                **({"protection": protection_result} if protection_result is not None else {}),
                **({"protection_cancel": protection_cancel} if protection_cancel is not None else {}),
            }
        except Exception as e:
            logger.error(f"Erro ao executar ordem para {symbol}: {e}")
            return {"status": "error", "reason": str(e)}

    async def _rebalance_protection_after_exit(self, symbol: str, remaining: float) -> Dict[str, Any] | None:
        """Saída parcial mantém proteção apenas do saldo remanescente."""
        if self.oco_manager is None:
            return None
        if remaining <= 1e-12:
            return await self._cancel_protection_after_exit(symbol)
        if self.db_manager is None or self.position_manager is None:
            return {"status": "protection_unverified", "reason": "sem ledger para redimensionar proteção"}
        row = next((item for item in self.position_manager.open_positions() if item["symbol"] == symbol), None)
        if row is not None and row.get("stop_loss") is not None and row.get("take_profit") is not None:
            active = self.db_manager.list_active_protection_orders(self.oco_manager.account_id)
            matching = [item for item in active if item.get("symbol") == symbol and abs(float(item.get("quantity") or 0) - remaining) <= 1e-12]
            stop = next((item for item in matching if item.get("client_order_id", "").startswith("zia_sl_") and abs(float(item.get("stop_price") or 0) - float(row["stop_loss"])) <= 1e-12), None)
            target = next((item for item in matching if item.get("client_order_id", "").startswith("zia_tp_") and abs(float(item.get("stop_price") or 0) - float(row["take_profit"])) <= 1e-12), None)
            if stop is not None and target is not None:
                return {"status": "success", "idempotent_reuse": True, "protections": [stop, target]}
        cancel = await self._cancel_protection_after_exit(symbol)
        if row is None or row.get("stop_loss") is None or row.get("take_profit") is None:
            return {"status": "partial", "cancel": cancel, "reason": "proteção requer revisão"}
        attached = await self.oco_manager.attach_protection({
            "symbol": symbol, "action": row["action"],
            "quantity": remaining, "filled_quantity": remaining,
            "client_order_id": row.get("order_id") or f"resize:{symbol}:{remaining:.12g}",
        }, float(row["stop_loss"]), float(row["take_profit"]), use_native_oco=False)
        return {"status": attached.get("status"), "resize": attached, "cancel": cancel}

    async def ingest_confirmed_order(self, order_data: Dict[str, Any], order_result: Dict[str, Any], *, attach_protection: bool = True) -> Dict[str, Any]:
        """Aplica somente fill confirmado; submissão sozinha nunca chama este método."""
        import math
        if not isinstance(order_result, dict):
            return {"status": "error", "reason": "evento inválido", "fill_ingested": False}
        status = str(order_result.get("status") or "").lower()
        if status not in {"success", "filled", "partially_filled"}:
            return {"status": status or "unknown", "reason": "sem confirmação de fill", "fill_ingested": False}
        symbol = str(order_data.get("symbol") or order_result.get("symbol") or "")
        action = str(order_data.get("action") or order_result.get("action") or "").lower()
        try:
            quantity = float(order_result.get("fill_quantity") or order_result.get("executed_qty_delta") or order_result.get("filled_quantity") or order_result.get("executed_qty") or 0.0)
            requested = float(order_result.get("requested_quantity") or order_result.get("quantity") or order_data.get("quantity") or 0.0)
            price = float(order_result.get("filled_price") or order_result.get("average_price") or order_data.get("price") or 0.0)
            commission = float(order_result.get("commission") or 0.0)
        except (TypeError, ValueError):
            return {"status": "error", "reason": "campos de fill inválidos", "fill_ingested": False}
        if not all(math.isfinite(v) for v in (quantity, requested, price, commission)) or min(quantity, requested, price) <= 0 or commission < 0 or quantity > requested + 1e-12 or not symbol or action not in {"buy", "sell"}:
            return {"status": "error", "reason": "fill inválido/oversize", "fill_ingested": False}
        if status == "partially_filled" and not any(key in order_result for key in ("fill_quantity", "executed_qty_delta", "fill_id")):
            return {"status": "error", "reason": "fill incremental sem identidade; ingestão bloqueada", "fill_ingested": False}
        identity = str(order_result.get("order_id") or order_result.get("exchange_order_id") or "")
        if not identity:
            return {"status": "error", "reason": "fill sem order_id", "fill_ingested": False}
        is_exit = bool(order_data.get("exit_reason"))
        try:
            if is_exit:
                outcome = await self._persist_exit(symbol, identity, price, quantity, commission, action=action, fill_id=order_result.get("fill_id"))
                protection = None
                cancel = None if outcome is None else await self._rebalance_protection_after_exit(symbol, float(outcome["remaining_quantity"]))
            else:
                outcome = await self._persist_entry(order_data, identity, price, quantity, commission, fill_id=order_result.get("fill_id"))
                cancel = None
                protection = None
                if attach_protection and self.oco_manager is not None and outcome is not None and order_data.get("stop_loss") is not None and order_data.get("take_profit") is not None:
                    protection = await self._rebalance_protection_after_exit(symbol, float(outcome["remaining_quantity"]))
        except Exception as exc:
            return {"status": "error", "reason": str(exc), "fill_ingested": False}
        return {"status": status, "order_id": identity, "symbol": symbol, "action": action, "filled_quantity": quantity, "filled_price": price, "commission": commission, "position": outcome, "protection": protection, "protection_cancel": cancel, "fill_ingested": outcome is not None and not outcome.get("idempotent", False), "execution_environment": str(order_result.get("execution_environment") or "simulated"), "pnl": self.position_manager.pnl_summary({symbol: price}) if self.position_manager else None}

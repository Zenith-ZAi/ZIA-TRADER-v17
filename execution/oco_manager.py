"""Gerenciamento de proteção pós-fill para paper, sandbox e adapters homologados."""
from __future__ import annotations

import asyncio
import logging
import hashlib
from typing import Any, Dict

logger = logging.getLogger(__name__)


class OCOManagerError(RuntimeError):
    """Erro no ciclo de proteção da posição."""


class OCOManager:
    """Anexa stop e alvo a uma posição já preenchida.

    O adapter pode fornecer ``place_oco_orders`` para uma operação nativa. Sem
    esse método, são enviadas duas ordens de proteção independentes, cada uma
    persistida com ``reduce_only`` e vinculada ao ``parent_client_order_id``.
    Em produção, o reconciler deve confirmar o cancelamento da proteção oposta
    após o primeiro fill.
    """

    def __init__(self, exchange_connector: Any, db_manager: Any | None = None, account_id: str = "default_account"):
        self.exchange_connector = exchange_connector
        self.db_manager = db_manager
        self.account_id = account_id

    @staticmethod
    def _client_id(parent: str, kind: str, sequence: int = 0) -> str:
        suffix = hashlib.sha256(f"{parent}:{kind}:{int(sequence)}".encode()).hexdigest()[:16]
        return f"zia_{kind}_{parent[-16:]}_{suffix}"

    def _protection_ids(self, parent: str, kind: str) -> list[str]:
        history = self.db_manager.list_protection_history(self.account_id, parent) if self.db_manager is not None and callable(getattr(self.db_manager, "list_protection_history", None)) else []
        prefix = f"zia_{kind}_"
        return [item["client_order_id"] for item in history if item.get("client_order_id", "").startswith(prefix)]

    async def _place_one(self, protection: Dict[str, Any]) -> Dict[str, Any]:
        native = getattr(self.exchange_connector, "place_protection_order", None)
        if native is not None:
            return dict(await native(protection))
        return dict(await self.exchange_connector.place_order(
            protection["symbol"],
            protection["action"],
            protection["order_type"],
            protection["quantity"],
            protection.get("limit_price") or protection.get("stop_price"),
        ))

    async def attach_protection(
        self,
        fill: Dict[str, Any],
        stop_loss: float,
        take_profit: float,
        use_native_oco: bool = True,
    ) -> Dict[str, Any]:
        symbol = str(fill.get("symbol") or "")
        parent = str(fill.get("client_order_id") or fill.get("order_id") or "")
        action = str(fill.get("action") or "").lower()
        quantity = float(fill.get("filled_quantity") or fill.get("quantity") or 0.0)
        if not symbol or action not in {"buy", "sell"} or quantity <= 0 or stop_loss <= 0 or take_profit <= 0:
            raise OCOManagerError("fill ou preços de proteção inválidos")
        # B11: stop/alvo também precisam respeitar tickSize/stepSize/minNotional.
        # Sem isso, a Binance Testnet rejeita a proteção com -1111 (precisão).
        normalizer = getattr(self.exchange_connector, "normalize_order_values", None)
        if callable(normalizer):
            try:
                normalized_stop = await normalizer(symbol, quantity, float(stop_loss))
                normalized_take = await normalizer(symbol, quantity, float(take_profit))
                quantity = float(normalized_stop.get("quantity", quantity))
                stop_loss = float(normalized_stop.get("price", stop_loss))
                take_profit = float(normalized_take.get("price", take_profit))
            except Exception as exc:
                raise OCOManagerError(f"filtros da exchange rejeitaram a proteção: {exc}") from exc
        exit_action = "sell" if action == "buy" else "buy"
        common = {
            "symbol": symbol,
            "action": exit_action,
            "quantity": quantity,
            "reduce_only": True,
            "parent_client_order_id": parent,
        }
        native = getattr(self.exchange_connector, "place_oco_orders", None)
        if native is not None and use_native_oco:
            result = dict(await native({**common, "stop_price": float(stop_loss), "take_profit": float(take_profit)}))
            if str(result.get("status", "")).lower() not in {"unsupported", "error"}:
                protections = result.get("protections", [])
                for item in protections:
                    if self.db_manager is not None:
                        self.db_manager.upsert_protection_order(self.account_id, {**common, **item})
                return {"status": result.get("status", "success"), "mode": "native_oco", "protections": protections, "parent_client_order_id": parent}

        history = self.db_manager.list_protection_history(self.account_id, parent) if self.db_manager is not None and callable(getattr(self.db_manager, "list_protection_history", None)) else []
        reused = []
        for kind, price in (("sl", stop_loss), ("tp", take_profit)):
            match = next((item for item in history if item.get("status") in {"open", "pending", "partially_filled"} and item.get("client_order_id", "").startswith(f"zia_{kind}_") and item.get("parent_client_order_id") == parent and item.get("symbol") == symbol and item.get("action") == exit_action and abs(float(item.get("quantity") or 0) - quantity) <= 1e-12 and abs(float(item.get("stop_price") or 0) - price) <= 1e-12), None)
            if match is not None:
                reused.append({**match, "reused": True})
        if len(reused) == 2:
            return {"status": "success", "mode": "separate_orders", "protections": reused, "parent_client_order_id": parent, "idempotent_reuse": True}
        market_protection = self.exchange_connector.__class__.__name__ == "SimulatedExecutionBroker"
        protections = [
            {
                **common,
                "client_order_id": self._client_id(parent, "sl", len(self._protection_ids(parent, "sl"))),
                "order_type": "stop_market" if market_protection else "stop_loss_limit",
                "stop_price": float(stop_loss),
                "limit_price": None if market_protection else float(stop_loss),
                "status": "pending",
            },
            {
                **common,
                "client_order_id": self._client_id(parent, "tp", len(self._protection_ids(parent, "tp"))),
                "order_type": "take_profit_market" if market_protection else "take_profit_limit",
                "stop_price": float(take_profit),
                "limit_price": None if market_protection else float(take_profit),
                "status": "pending",
            },
        ]
        results = []
        for protection in protections:
            if self.db_manager is not None:
                self.db_manager.upsert_protection_order(self.account_id, protection)
            try:
                result = await self._place_one(protection)
                result = {**protection, **result, "status": result.get("status", "success")}
                accepted = str(result.get("status") or "").lower() in {"success", "accepted", "open", "pending", "partially_filled"}
                if self.db_manager is not None:
                    self.db_manager.update_protection_order(
                        protection["client_order_id"],
                        exchange_order_id=result.get("order_id"),
                        status="open" if accepted else str(result.get("status")),
                    )
                results.append(result)
            except Exception as exc:
                logger.error("Falha ao anexar proteção %s: %s", protection["client_order_id"], exc)
                if self.db_manager is not None:
                    self.db_manager.update_protection_order(protection["client_order_id"], status="error")
                results.append({**protection, "status": "error", "reason": str(exc)})
        accepted = lambda item: str(item.get("status") or "").lower() in {"success", "accepted", "open", "pending", "partially_filled"}
        status = "success" if all(accepted(item) for item in results) else "partial" if any(accepted(item) for item in results) else "error"
        return {"status": status, "mode": "separate_orders", "protections": results, "parent_client_order_id": parent}

    async def _cancel_record(self, item: Dict[str, Any]) -> Dict[str, Any]:
        order_id = item.get("exchange_order_id")
        canceller = getattr(self.exchange_connector, "cancel_order", None)
        if not order_id or not callable(canceller):
            return {"status": "error", "reason": "proteção sem exchange_order_id; cancelamento não confirmado"}
        reader = getattr(self.exchange_connector, "get_order_status", None)
        if callable(reader):
            remote = await reader(order_id)
            terminal = str(remote.get("status") or "").lower()
            if terminal in {"filled", "canceled", "cancelled", "canceled_by_user", "rejected", "expired"}:
                if self.db_manager is not None:
                    self.db_manager.update_protection_order(item["client_order_id"], status=terminal)
                return {**remote, "idempotent_reuse": True}
        result = await canceller(order_id)
        if not isinstance(result, dict) or str(result.get("status") or "").lower() not in {"success", "cancelled", "canceled", "canceled_by_user", "partially_filled"}:
            return {"status": "error", "order_id": order_id, "reason": "cancelamento remoto não confirmado", "exchange": result}
        if self.db_manager is not None:
            self.db_manager.update_protection_order(item["client_order_id"], status="canceled" if str(result.get("status")).lower() in {"success", "cancelled", "canceled", "canceled_by_user"} else "partially_filled")
        return result

    async def cancel_for_parent(self, parent_client_order_id: str) -> Dict[str, Any]:
        protections = self.db_manager.list_active_protection_orders(self.account_id, parent_client_order_id) if self.db_manager is not None else []
        results = []
        for item in protections:
            try:
                results.append(await self._cancel_record(item))
            except Exception as exc:
                results.append({"status": "error", "order_id": item.get("exchange_order_id"), "reason": str(exc)})
        return {"parent_client_order_id": parent_client_order_id, "cancelled": results, "status": "success" if all(item.get("status") != "error" for item in results) else "partial"}

    async def cancel_for_symbol(self, symbol: str) -> Dict[str, Any]:
        """Cancela proteções ativas do símbolo após uma saída.

        A posição pode ter sido aberta por qualquer entrada anterior; o ledger
        não guarda o ``parent_client_order_id`` da entrada. Filtrar pelo símbolo
        evita deixar stops/alvos órfãos na exchange depois que a posição fecha.
        """
        canonical = str(symbol or "").replace("/", "").upper()
        protections = self.db_manager.list_active_protection_orders(self.account_id) if self.db_manager is not None else []
        protections = [
            item
            for item in protections
            if str(item.get("symbol") or "").replace("/", "").upper() == canonical
        ]
        results = []
        for item in protections:
            try:
                results.append(await self._cancel_record(item))
            except Exception as exc:
                results.append({"status": "error", "order_id": item.get("exchange_order_id"), "reason": str(exc)})
        return {
            "symbol": symbol,
            "cancelled": results,
            "status": "success" if all(item.get("status") != "error" for item in results) else "partial",
        }

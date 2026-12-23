"""B13: broker virtual determinístico para replay; nunca acessa uma exchange.

Submissão != fill. Ordens ficam abertas até um evento explícito ou uma marca
de mercado fornecida pelo replay. Todas as quantidades/preços são finitos e
positivos, os saldos são virtuais e as comissões são cobradas em USDT.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from typing import Any


class SimulatedBrokerError(ValueError):
    pass


@dataclass
class SimulatedOrder:
    client_order_id: str
    order_id: str
    symbol: str
    action: str
    order_type: str
    quantity: float
    price: float | None
    filled_quantity: float = 0.0
    average_price: float = 0.0
    commission: float = 0.0
    status: str = "open"
    stop_price: float | None = None
    limit_price: float | None = None
    reduce_only: bool = False
    parent_client_order_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "order_id": self.order_id,
            "client_order_id": self.client_order_id,
            "symbol": self.symbol,
            "action": self.action,
            "order_type": self.order_type,
            "requested_quantity": self.quantity,
            "quantity": self.quantity,
            "filled_quantity": self.filled_quantity,
            "average_price": self.average_price,
            "filled_price": self.average_price,
            "commission": self.commission,
            "stop_price": self.stop_price,
            "limit_price": self.limit_price,
            "reduce_only": self.reduce_only,
            "parent_client_order_id": self.parent_client_order_id,
            "execution_environment": "simulated",
            "simulated": True,
        }


class SimulatedExecutionBroker:
    """Adapter de contrato compatível, com fills somente por evento do replay."""

    TERMINAL = {"filled", "canceled", "rejected", "expired"}
    execution_environment = "simulated"

    def __init__(self, *, initial_cash: float = 10_000.0, fee_rate: float = 0.001):
        if not math.isfinite(initial_cash) or initial_cash <= 0:
            raise SimulatedBrokerError("initial_cash deve ser positivo e finito")
        if not math.isfinite(fee_rate) or not 0 <= fee_rate < 1:
            raise SimulatedBrokerError("fee_rate inválido")
        self.is_connected = False
        self.fee_rate = float(fee_rate)
        self.cash = float(initial_cash)
        self.balances: dict[str, float] = {"USDT": float(initial_cash)}
        self.positions: dict[str, dict[str, Any]] = {}
        self.orders: dict[str, SimulatedOrder] = {}
        self.by_exchange_id: dict[str, str] = {}
        self.marks: dict[str, float] = {}
        self.timestamps: dict[str, str] = {}
        self.events: list[dict[str, Any]] = []
        self.halted = False
        self._sequence = 0
        self._fill_sequence = 0

    @staticmethod
    def _positive(value: Any, name: str) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise SimulatedBrokerError(f"{name} inválido") from exc
        if not math.isfinite(number) or number <= 0:
            raise SimulatedBrokerError(f"{name} deve ser positivo e finito")
        return number

    @staticmethod
    def _assets(symbol: str) -> tuple[str, str]:
        compact = str(symbol or "").replace("/", "").replace("-", "").replace("_", "").upper()
        if not compact.endswith("USDT") or len(compact) <= 4:
            raise SimulatedBrokerError("broker B13 suporta pares <base>/USDT")
        return compact[:-4], "USDT"

    async def connect(self) -> None:
        self.is_connected = True
        self._record("connected", {})

    async def close(self) -> None:
        self.is_connected = False
        self._record("disconnected", {})

    def _record(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append({"sequence": self._sequence, "event": event, **payload})
        self._sequence += 1

    def _require_connected(self, *, write: bool = True) -> None:
        if not self.is_connected:
            raise SimulatedBrokerError("broker simulado desconectado")
        if write and self.halted:
            raise SimulatedBrokerError("broker simulado em emergency stop")

    def _order(self, identity: str) -> SimulatedOrder:
        key = self.by_exchange_id.get(str(identity), str(identity))
        order = self.orders.get(key)
        if order is None:
            raise SimulatedBrokerError("ordem simulada inexistente")
        return order

    def fund(self, asset: str, quantity: float) -> None:
        """Fixture explícita; não representa uma ordem nem cria credencial."""
        self._require_connected()
        asset = str(asset).upper()
        self.balances[asset] = self.balances.get(asset, 0.0) + self._positive(quantity, "quantity")
        self._record("virtual_funding", {"asset": asset, "quantity": self.balances[asset]})

    def advance_market(self, symbol: str, price: float, observed_at: str) -> dict[str, Any]:
        """Atualiza o cursor do replay e processa somente ordens condicionais."""
        self._require_connected()
        mark = self._positive(price, "price")
        datetime.fromisoformat(str(observed_at).replace("Z", "+00:00")).astimezone(timezone.utc)
        self.marks[symbol] = mark
        self.timestamps[symbol] = observed_at
        filled: list[dict[str, Any]] = []
        for order in list(self.orders.values()):
            if order.symbol != symbol or order.status not in {"open", "partially_filled"}:
                continue
            conditional = order.order_type in {"stop_loss_limit", "take_profit_limit", "stop_limit", "stop_market", "take_profit_market"}
            if order.order_type == "limit" and not conditional:
                crossing = mark <= order.price if order.action == "buy" else mark >= order.price
                if not crossing:
                    continue
            elif conditional:
                trigger = order.stop_price
                if trigger is None:
                    continue
                is_take_profit = order.order_type in {"take_profit_limit", "take_profit_market"}
                if order.action == "sell":
                    triggered = mark >= trigger if is_take_profit else mark <= trigger
                else:
                    triggered = mark <= trigger if is_take_profit else mark >= trigger
                if not triggered:
                    continue
                if order.order_type in {"stop_market", "take_profit_market"}:
                    filled.append(self.fill_order(order.client_order_id, price=mark))
                    continue
                limit = order.limit_price or trigger
                acceptable = mark >= limit if order.action == "sell" else mark <= limit
                if not acceptable:
                    continue
            else:
                continue
            execution_price = (min(mark, order.limit_price) if order.action == "sell" else max(mark, order.limit_price)) if conditional else mark
            result = self.fill_order(order.client_order_id, price=execution_price)
            filled.append(result)
        return {"mark": mark, "observed_at": observed_at, "filled": filled}

    async def get_historical_data(self, symbol: str, timeframe: str, limit: int = 100):
        raise SimulatedBrokerError("use o replay de dataset real; broker não gera OHLCV sintético")

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        self._require_connected()
        if symbol not in self.marks:
            raise SimulatedBrokerError("sem marca de mercado no cursor do replay")
        price = self.marks[symbol]
        return {
            "symbol": symbol,
            "last": price,
            "bid": price,
            "ask": price,
            "volume": 0.0,
            "timestamp": self.timestamps[symbol],
            "timestamp_source": "simulated_replay",
            "execution_environment": "simulated",
        }

    async def get_order_book(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        self._require_connected()
        if symbol not in self.marks:
            raise SimulatedBrokerError("sem marca para order book simulado")
        # Ausência de profundidade histórica real é explícita: não inventar
        # liquidez nem fingir que o book foi medido.
        return {"symbol": symbol, "bids": [], "asks": [], "complete": False}

    async def place_order(
        self,
        symbol: str,
        action: str,
        order_type: str,
        quantity: float,
        price: float | None = None,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_connected()
        if not client_order_id:
            raise SimulatedBrokerError("client_order_id obrigatório no broker determinístico")
        self._assets(symbol)
        action = str(action).lower()
        order_type = str(order_type).lower()
        if action not in {"buy", "sell"} or order_type not in {"market", "limit", "stop_loss_limit", "take_profit_limit", "stop_limit", "stop_market", "take_profit_market"}:
            raise SimulatedBrokerError("action/order_type inválidos")
        quantity = self._positive(quantity, "quantity")
        price_value = self._positive(price, "price") if price is not None else None
        if order_type == "limit" and price_value is None:
            raise SimulatedBrokerError("ordem limit exige preço")
        previous = self.orders.get(client_order_id)
        if previous is not None:
            same = (previous.symbol, previous.action, previous.order_type, previous.quantity, previous.price) == (symbol, action, order_type, quantity, price_value)
            if not same:
                raise SimulatedBrokerError("client_order_id conflita com parâmetros de outra intenção")
            return {**previous.as_dict(), "idempotent_reuse": True}
        order = SimulatedOrder(
            client_order_id=client_order_id,
            order_id=f"sim_virtual_{len(self.orders) + 1:08d}",
            symbol=symbol,
            action=action,
            order_type=order_type,
            quantity=quantity,
            price=price_value,
        )
        self.orders[client_order_id] = order
        self.by_exchange_id[order.order_id] = client_order_id
        self._record("order_accepted", order.as_dict())
        result = {**order.as_dict(), "idempotent_reuse": False}
        if order_type == "market":
            result.update(self.fill_order(client_order_id))
        elif symbol in self.marks and order_type == "limit":
            mark = self.marks[symbol]
            crossing = mark <= price_value if action == "buy" else mark >= price_value
            if crossing:
                result.update(self.fill_order(client_order_id))
        return result

    async def place_protection_order(self, protection: dict[str, Any]) -> dict[str, Any]:
        self._require_connected()
        order_type = str(protection.get("order_type") or "stop_market").lower()
        if order_type not in {"stop_loss_limit", "take_profit_limit", "stop_limit", "stop_market", "take_profit_market"}:
            raise SimulatedBrokerError("proteção exige tipo condicional, não market imediato")
        stop = self._positive(protection.get("stop_price"), "stop_price")
        is_market = order_type in {"stop_market", "take_profit_market"}
        limit = None if is_market else self._positive(protection.get("limit_price") or stop, "limit_price")
        action = str(protection.get("action") or "").lower()
        symbol = str(protection.get("symbol") or "")
        base, _ = self._assets(symbol)
        if not is_market and action == "sell" and stop < limit:
            raise SimulatedBrokerError("stop sell deve ficar acima do limit")
        if not is_market and action == "buy" and stop > limit:
            raise SimulatedBrokerError("stop buy deve ficar abaixo do limit")
        result = await self.place_order(
            symbol, action, order_type, protection["quantity"], limit,
            client_order_id=protection["client_order_id"],
        )
        order = self._order(protection["client_order_id"])
        order.stop_price = stop
        order.limit_price = limit
        order.reduce_only = bool(protection.get("reduce_only"))
        order.parent_client_order_id = protection.get("parent_client_order_id")
        self._record("protection_armed", order.as_dict())
        return {**order.as_dict(), "idempotent_reuse": result.get("idempotent_reuse", False)}

    async def place_oco_orders(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"status": "unsupported", "reason": "B13 valida stop/alvo separados com cancelamento do irmão"}

    def fill_order(
        self,
        identity: str,
        *,
        quantity: float | None = None,
        price: float | None = None,
    ) -> dict[str, Any]:
        """Injeta fill do replay uma vez; o ledger de posições é do chamador."""
        self._require_connected()
        order = self._order(identity)
        if order.status in self.TERMINAL:
            if order.status == "filled":
                return {**order.as_dict(), "idempotent_reuse": True}
            raise SimulatedBrokerError("ordem terminal não aceita novo fill")
        if order.status == "partially_filled":
            raise SimulatedBrokerError("B13 exige event id por fill; use fill_order_event")
        return self.fill_order_event(order.client_order_id, None, quantity or order.quantity, price)

    def fill_order_event(self, identity: str, fill_id: str | None, quantity: float, price: float | None = None) -> dict[str, Any]:
        """Um fill explícito por id; repetir o mesmo id nunca duplica o saldo."""
        self._require_connected()
        order = self._order(identity)
        if fill_id is not None and not isinstance(fill_id, str):
            raise SimulatedBrokerError("fill_id deve ser texto")
        if fill_id is None:
            self._fill_sequence += 1
            fill_id = f"sim_fill_{self._fill_sequence:08d}"
        if any(e.get("event") == "fill" and e.get("fill_id") == fill_id and e.get("client_order_id") == order.client_order_id for e in self.events):
            previous_event = next(e for e in self.events if e.get("event") == "fill" and e.get("fill_id") == fill_id and e.get("client_order_id") == order.client_order_id)
            return {**order.as_dict(), "fill_id": fill_id, "fill_quantity": previous_event["quantity"], "idempotent_reuse": True}
        if order.status in self.TERMINAL:
            raise SimulatedBrokerError("ordem terminal não aceita fill")
        qty = self._positive(quantity, "fill quantity")
        remaining = order.quantity - order.filled_quantity
        if qty > remaining + 1e-12:
            raise SimulatedBrokerError("fill excede a quantidade solicitada")
        qty = min(qty, remaining)
        if price is not None:
            execution_price = self._positive(price, "fill price")
        elif order.order_type == "market" or order.price is None:
            execution_price = self._positive(self.marks.get(order.symbol), "mark price")
        else:
            execution_price = order.price
        base, quote = self._assets(order.symbol)
        notional = qty * execution_price
        fee = notional * self.fee_rate
        if order.action == "buy":
            cost = notional + fee
            if self.balances.get(quote, 0.0) + 1e-9 < cost:
                order.status = "rejected"
                self._record("order_rejected", {"client_order_id": order.client_order_id, "reason": "virtual_cash_insufficient"})
                raise SimulatedBrokerError("saldo virtual insuficiente para preço + comissão")
            if order.reduce_only:
                raise SimulatedBrokerError("reduce_only não pode aumentar exposição")
            self.balances[quote] = self.balances.get(quote, 0.0) - cost
            self.balances[base] = self.balances.get(base, 0.0) + qty
            position = self.positions.setdefault(order.symbol, {"symbol": order.symbol, "quantity": 0.0, "average_price": 0.0})
            old = position["quantity"]
            position["average_price"] = (old * position["average_price"] + qty * execution_price) / (old + qty)
            position["quantity"] = old + qty
        else:
            if self.balances.get(base, 0.0) + 1e-9 < qty:
                order.status = "rejected"
                self._record("order_rejected", {"client_order_id": order.client_order_id, "reason": "virtual_base_insufficient_no_short"})
                raise SimulatedBrokerError("spot virtual: ativo base insuficiente; short não permitido")
            self.balances[base] = self.balances.get(base, 0.0) - qty
            self.balances[quote] = self.balances.get(quote, 0.0) + notional - fee
            position = self.positions.get(order.symbol)
            if position is None:
                raise SimulatedBrokerError("spot virtual sem posição para reduzir")
            position["quantity"] -= qty
            if position["quantity"] <= 1e-12:
                position["quantity"] = 0.0
        self.cash = self.balances["USDT"]
        previous_notional = order.filled_quantity * order.average_price
        order.filled_quantity += qty
        order.average_price = (previous_notional + notional) / order.filled_quantity
        order.commission += fee
        order.status = "filled" if remaining - qty <= 1e-12 else "partially_filled"
        self._record("fill", {
            "fill_id": fill_id, "client_order_id": order.client_order_id,
            "symbol": order.symbol, "action": order.action, "quantity": qty,
            "price": execution_price, "fee": fee, "status": order.status,
        })
        if order.status == "filled":
            # A ordem irmã só é cancelada depois do fill explícito. Um alvo não
            # disparado permanece vivo; ele nunca preenche na abertura.
            if order.reduce_only:
                for sibling in list(self.orders.values()):
                    same_set = sibling.parent_client_order_id == order.parent_client_order_id or (
                        sibling.symbol == order.symbol and sibling.action == order.action
                        and sibling.reduce_only and sibling.quantity == order.quantity
                    )
                    if sibling.client_order_id != order.client_order_id and same_set and sibling.status in {"open", "partially_filled"}:
                        sibling.status = "canceled"
                        self._record("sibling_canceled", sibling.as_dict())
        return {**order.as_dict(), "fill_id": fill_id, "fill_quantity": qty, "cumulative_filled_quantity": order.filled_quantity, "idempotent_reuse": False}

    async def cancel_order(self, order_id: str, symbol: str | None = None) -> dict[str, Any]:
        self._require_connected()
        order = self._order(order_id)
        if order.status == "filled":
            raise SimulatedBrokerError("ordem preenchida não pode ser cancelada")
        if order.status in {"canceled", "rejected", "expired"}:
            return {**order.as_dict(), "idempotent_reuse": True}
        order.status = "canceled"
        self._record("order_canceled", order.as_dict())
        return {**order.as_dict(), "idempotent_reuse": False}

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        self._require_connected(write=False)
        return self._order(order_id).as_dict()

    async def get_order_by_client_order_id(self, client_order_id: str, symbol: str) -> dict[str, Any] | None:
        self._require_connected(write=False)
        order = self.orders.get(client_order_id)
        return order.as_dict() if order is not None and order.symbol == symbol else None

    async def get_open_orders(self) -> list[dict[str, Any]]:
        self._require_connected(write=False)
        return [order.as_dict() for order in self.orders.values() if order.status in {"open", "partially_filled"}]

    async def get_positions(self) -> list[dict[str, Any]]:
        self._require_connected(write=False)
        return [{**position, "execution_environment": "simulated"} for position in self.positions.values() if position["quantity"] > 0]

    async def get_account_balance(self) -> dict[str, float]:
        self._require_connected(write=False)
        return dict(self.balances)

    def canonical_symbol(self, symbol: str) -> str:
        """Canonical pair normalization; does not resolve remote exchange metadata."""
        compact = str(symbol or "").strip().upper().replace("/", "").replace("-", "").replace("_", "")
        if not compact.endswith("USDT") or len(compact) <= 4:
            raise SimulatedBrokerError("broker virtual exige par <base>/USDT")
        return compact[:-4] + "/USDT"

    async def normalize_order_values(self, symbol: str, quantity: float, price: float | None = None) -> dict[str, float]:
        result = {"quantity": self._positive(quantity, "quantity")}
        if price is not None:
            result["price"] = self._positive(price, "price")
        return result

    async def trigger_kill_switch(self, reason: str = "manual") -> dict[str, Any]:
        self.halted = True
        cancelled = []
        for order in self.orders.values():
            if order.status in {"open", "partially_filled"}:
                order.status = "canceled"
                cancelled.append(order.client_order_id)
        self._record("emergency_stop", {"reason": str(reason), "cancelled": cancelled})
        return {"status": "halted", "execution_environment": "simulated", "cancelled": cancelled}

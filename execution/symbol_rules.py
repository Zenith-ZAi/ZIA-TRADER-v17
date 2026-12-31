"""B19.5 — Deterministic Binance ``exchangeInfo`` symbol filters.

Shared by the public real-market gateway and the Testnet execution adapter so
that quantity/price precision and minimum-notional checks are identical in
both environments. All arithmetic uses :class:`decimal.Decimal`; quantities are
always floored to the lot step and never rounded up.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any


class SymbolRuleError(ValueError):
    """Raised when an order value violates the exchange filters."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _decimal(raw: Any) -> Decimal:
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        raise SymbolRuleError("invalid_filter_value") from None
    if not value.is_finite():
        raise SymbolRuleError("invalid_filter_value")
    return value


@dataclass(frozen=True)
class SymbolFilters:
    symbol: str
    status: str = "TRADING"
    base_asset: str = ""
    quote_asset: str = ""
    min_price: Decimal = Decimal("0")
    max_price: Decimal | None = None
    tick_size: Decimal = Decimal("0.00000001")
    step_size: Decimal = Decimal("0.00000001")
    min_qty: Decimal = Decimal("0")
    max_qty: Decimal | None = None
    market_step_size: Decimal | None = None
    min_notional: Decimal = Decimal("0")
    notional_applies_to_market: bool = True
    max_num_orders: int | None = None
    _filters_seen: tuple[str, ...] = field(default=(), repr=False)

    def quantize_qty(self, qty: Decimal) -> Decimal:
        """Floor ``qty`` to the lot step and validate min/max quantity."""
        quantity = _decimal(qty)
        if quantity <= 0:
            raise SymbolRuleError("quantity_not_positive")
        step = self.step_size if self.step_size > 0 else Decimal("1")
        floored = (quantity / step).to_integral_value(rounding=ROUND_DOWN) * step
        if floored <= 0:
            raise SymbolRuleError("quantity_below_step_size")
        if floored < self.min_qty:
            raise SymbolRuleError("quantity_below_min_qty")
        if self.max_qty is not None and floored > self.max_qty:
            raise SymbolRuleError("quantity_above_max_qty")
        return floored.normalize()

    def quantize_price(self, price: Decimal) -> Decimal:
        """Round ``price`` DOWN to the tick size and validate bounds."""
        value = _decimal(price)
        if value <= 0:
            raise SymbolRuleError("price_not_positive")
        tick = self.tick_size if self.tick_size > 0 else Decimal("0.00000001")
        floored = (value / tick).to_integral_value(rounding=ROUND_DOWN) * tick
        if floored < self.min_price:
            raise SymbolRuleError("price_below_min_price")
        if self.max_price is not None and floored > self.max_price:
            raise SymbolRuleError("price_above_max_price")
        return floored.normalize()

    def check_notional(self, qty: Decimal, reference_price: Decimal, *, is_market: bool = False) -> Decimal:
        notional = _decimal(qty) * _decimal(reference_price)
        if not self.notional_applies_to_market and is_market:
            return notional
        if self.min_notional > 0 and notional < self.min_notional:
            raise SymbolRuleError("notional_below_min_notional")
        return notional

    def validate_order(self, *, qty: Decimal, price: Decimal | None = None,
                       reference_price: Decimal | None = None) -> dict[str, Decimal]:
        """Validate an order and return normalized (floored) quantity/price."""
        if self.status != "TRADING":
            raise SymbolRuleError("symbol_not_trading")
        normalized_qty = self.quantize_qty(qty)
        normalized_price: Decimal | None = None
        if price is not None:
            normalized_price = self.quantize_price(price)
        basis = normalized_price if normalized_price is not None else reference_price
        if basis is None:
            raise SymbolRuleError("reference_price_required")
        notional = self.check_notional(normalized_qty, basis, is_market=normalized_price is None)
        result = {"qty": normalized_qty, "notional": notional}
        if normalized_price is not None:
            result["price"] = normalized_price
        return result


def parse_symbol_filters(symbol_info: dict[str, Any]) -> SymbolFilters:
    """Build :class:`SymbolFilters` from one ``symbols[]`` entry of ``exchangeInfo``."""
    if not isinstance(symbol_info, dict) or not symbol_info.get("symbol"):
        raise SymbolRuleError("invalid_symbol_info")
    values: dict[str, Any] = {
        "symbol": str(symbol_info.get("symbol")),
        "status": str(symbol_info.get("status", "TRADING")),
        "base_asset": str(symbol_info.get("baseAsset", "")),
        "quote_asset": str(symbol_info.get("quoteAsset", "")),
    }
    seen: list[str] = []
    for flt in symbol_info.get("filters", []) or []:
        if not isinstance(flt, dict):
            continue
        kind = flt.get("filterType")
        seen.append(str(kind))
        if kind == "PRICE_FILTER":
            values["min_price"] = _decimal(flt.get("minPrice", "0"))
            if flt.get("maxPrice") not in (None, "", "0", "0.00000000"):
                values["max_price"] = _decimal(flt["maxPrice"])
            if _decimal(flt.get("tickSize", "0")) > 0:
                values["tick_size"] = _decimal(flt["tickSize"])
        elif kind == "LOT_SIZE":
            if _decimal(flt.get("stepSize", "0")) > 0:
                values["step_size"] = _decimal(flt["stepSize"])
            values["min_qty"] = _decimal(flt.get("minQty", "0"))
            if flt.get("maxQty") not in (None, "", "0", "0.00000000"):
                values["max_qty"] = _decimal(flt["maxQty"])
        elif kind == "MARKET_LOT_SIZE":
            if _decimal(flt.get("stepSize", "0")) > 0:
                values["market_step_size"] = _decimal(flt["stepSize"])
        elif kind in ("MIN_NOTIONAL", "NOTIONAL"):
            values["min_notional"] = _decimal(flt.get("minNotional", flt.get("notional", "0")))
            values["notional_applies_to_market"] = bool(flt.get("applyToMarket", True))
        elif kind == "MAX_NUM_ORDERS":
            try:
                values["max_num_orders"] = int(flt.get("maxNumOrders", 0)) or None
            except (TypeError, ValueError):
                values["max_num_orders"] = None
    return SymbolFilters(_filters_seen=tuple(seen), **values)


def select_symbol_filters(exchange_info: dict[str, Any], symbol: str) -> SymbolFilters:
    target = str(symbol or "").strip().upper()
    for item in (exchange_info or {}).get("symbols", []) or []:
        if isinstance(item, dict) and str(item.get("symbol", "")).upper() == target:
            return parse_symbol_filters(item)
    raise SymbolRuleError("symbol_not_found")


__all__ = ["SymbolFilters", "SymbolRuleError", "parse_symbol_filters", "select_symbol_filters"]

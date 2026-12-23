"""Ledger de posições B5: preço médio, taxas, P&L e saídas parciais.

A exchange continua sendo a autoridade sobre fills; este módulo é a fonte
interna auditável. Toda mutação é idempotente por ``fill_key`` e ocorre em uma
única transação, de modo que repetir a mesma execução não altera quantidade,
taxas nem P&L.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict

from sqlalchemy.orm import Session

from database import PositionFillV1, PositionLedgerV1, utc_now


class PositionError(ValueError):
    """Fill rejeitado: quantidade/preço inválidos ou saída maior que a posição."""


@dataclass(frozen=True)
class FillOutcome:
    position_id: int
    fill_key: str
    action: str
    quantity: float
    price: float
    fee: float
    realized_pnl: float
    remaining_quantity: float
    average_entry_price: float
    status: str
    idempotent: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "position_id": self.position_id,
            "fill_key": self.fill_key,
            "action": self.action,
            "quantity": self.quantity,
            "price": self.price,
            "fee": self.fee,
            "realized_pnl": self.realized_pnl,
            "remaining_quantity": self.remaining_quantity,
            "average_entry_price": self.average_entry_price,
            "status": self.status,
            "idempotent": self.idempotent,
        }


def _finite_positive(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise PositionError(f"{field} inválido") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise PositionError(f"{field} deve ser finito e positivo")
    return number


class PositionManager:
    """Aplica fills ao ledger sem criar caminho alternativo de execução."""

    def __init__(self, db_manager: Any, account_id: str = "default_account", epsilon: float = 1e-9):
        self.db_manager = db_manager
        self.account_id = str(account_id)
        self.epsilon = float(epsilon)

    @staticmethod
    def build_fill_key(
        order_id: str | None,
        action: str,
        quantity: float,
        price: float,
        client_order_id: str | None = None,
        fill_id: str | None = None,
        account_id: str | None = None,
    ) -> str:
        identity = str(fill_id or order_id or client_order_id or "unknown")
        # A chave global inclui a conta: o mesmo order/fill ID devolvido por
        # outra conta não pode reaproveitar a posição da primeira.
        return f"{account_id or 'legacy'}:{identity}:{action}:{quantity:.12g}:{price:.12g}"

    def _outcome(self, position: PositionLedgerV1, fill: PositionFillV1, *, idempotent: bool = False) -> Dict[str, Any]:
        return FillOutcome(
            position_id=int(position.id),
            fill_key=str(fill.fill_key),
            action=str(fill.action),
            quantity=float(fill.quantity),
            price=float(fill.price),
            fee=float(fill.fee),
            realized_pnl=float(fill.realized_pnl),
            remaining_quantity=float(position.quantity),
            average_entry_price=float(position.average_entry_price),
            status=str(position.status),
            idempotent=idempotent,
        ).as_dict()

    def apply_fill(
        self,
        *,
        symbol: str,
        action: str,
        quantity: float,
        price: float,
        fee: float = 0.0,
        order_id: str | None = None,
        client_order_id: str | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        breakeven_trigger: float | None = None,
        source: str = "exchange",
        fill_id: str | None = None,
    ) -> Dict[str, Any]:
        """Aplica entrada, adição, saída parcial ou fechamento.

        Ação igual à da posição aberta adiciona exposição com preço médio
        ponderado; ação oposta reduz a quantidade e realiza P&L. Uma saída
        maior que o saldo é rejeitada (spot não abre posição vendida).
        """
        symbol = str(symbol or "").strip()
        action = str(action or "").lower()
        if not symbol:
            raise PositionError("symbol obrigatório")
        if action not in {"buy", "sell"}:
            raise PositionError("action deve ser buy ou sell")
        quantity = _finite_positive(quantity, "quantity")
        price = _finite_positive(price, "price")
        try:
            fee = float(fee or 0.0)
        except (TypeError, ValueError) as exc:
            raise PositionError("fee inválido") from exc
        if not math.isfinite(fee) or fee < 0.0:
            raise PositionError("fee deve ser finito e não negativo")

        fill_key = self.build_fill_key(order_id, action, quantity, price, client_order_id, fill_id=fill_id, account_id=self.account_id)
        session: Session = self.db_manager.SessionLocal()
        try:
            # Cada fill usa uma nova sessão; não reutilizar identidade de outra
            # conta já commitada na identity map da sessão SQLAlchemy.
            session.expire_all()
            existing = session.query(PositionFillV1).filter(PositionFillV1.fill_key == fill_key, PositionFillV1.account_id == self.account_id).first()
            if existing is not None:
                position = session.query(PositionLedgerV1).filter(PositionLedgerV1.id == existing.position_id).first()
                return self._outcome(position, existing, idempotent=True)

            position = (
                session.query(PositionLedgerV1)
                .filter(
                    PositionLedgerV1.account_id == self.account_id,
                    PositionLedgerV1.symbol == symbol,
                    PositionLedgerV1.status == "open",
                )
                .with_for_update()
                .first()
            )
            realized = 0.0
            if position is None:
                if action == "sell":
                    raise PositionError("venda spot sem posição aberta: short não permitido")
                position = PositionLedgerV1(
                    account_id=self.account_id,
                    symbol=symbol,
                    action=action,
                    quantity=quantity,
                    average_entry_price=price,
                    fees_paid=fee,
                    entry_fees_paid=fee,
                    realized_pnl=0.0,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    breakeven_trigger=breakeven_trigger,
                    status="open",
                    last_order_id=order_id,
                )
                session.add(position)
                session.flush()
            elif position.action == action:
                previous_quantity = float(position.quantity)
                new_quantity = previous_quantity + quantity
                position.average_entry_price = (
                    (previous_quantity * float(position.average_entry_price)) + (quantity * price)
                ) / new_quantity
                position.quantity = new_quantity
                position.fees_paid = float(position.fees_paid) + fee
                position.entry_fees_paid = float(position.entry_fees_paid) + fee
                position.last_order_id = order_id or position.last_order_id
                for field, value in (("stop_loss", stop_loss), ("take_profit", take_profit), ("breakeven_trigger", breakeven_trigger)):
                    if value is not None:
                        setattr(position, field, value)
            else:
                available = float(position.quantity)
                if quantity > available + self.epsilon:
                    raise PositionError(
                        f"saída de {quantity} excede a posição aberta de {available}"
                    )
                exit_quantity = min(quantity, available)
                entry_fee_allocated = 0.0
                if available > self.epsilon:
                    entry_fee_allocated = float(position.entry_fees_paid) * (exit_quantity / available)
                gross = (
                    (price - float(position.average_entry_price)) * exit_quantity
                    if position.action == "buy"
                    else (float(position.average_entry_price) - price) * exit_quantity
                )
                realized = gross - fee - entry_fee_allocated
                position.quantity = max(0.0, available - exit_quantity)
                position.realized_pnl = float(position.realized_pnl) + realized
                position.fees_paid = float(position.fees_paid) + fee
                position.entry_fees_paid = max(0.0, float(position.entry_fees_paid) - entry_fee_allocated)
                position.last_order_id = order_id or position.last_order_id
                if position.quantity <= self.epsilon:
                    position.quantity = 0.0
                    position.status = "closed"
                    position.closed_at = utc_now()
                position.updated_at = utc_now()

            fill = PositionFillV1(
                fill_key=fill_key,
                position_id=position.id,
                account_id=self.account_id,
                symbol=symbol,
                action=action,
                quantity=quantity,
                price=price,
                fee=fee,
                realized_pnl=realized,
                order_id=order_id,
                client_order_id=client_order_id,
                source=str(source),
                filled_at=utc_now(),
            )
            session.add(fill)
            session.commit()
            session.refresh(position)
            session.refresh(fill)
            return self._outcome(position, fill)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def open_positions(self) -> list[Dict[str, Any]]:
        rows = self.db_manager.get_open_position_ledger(self.account_id)
        return [
            {
                "position_id": int(row.id),
                "symbol": str(row.symbol),
                "action": str(row.action),
                "quantity": float(row.quantity),
                "average_entry_price": float(row.average_entry_price),
                "fees_paid": float(row.fees_paid),
                "realized_pnl": float(row.realized_pnl),
                "stop_loss": row.stop_loss,
                "take_profit": row.take_profit,
                "status": str(row.status),
            }
            for row in rows
        ]

    def unrealized_pnl(self, marks: Dict[str, float]) -> Dict[str, Any]:
        """Marca posições a mercado sem alterar o ledger; ausência de preço falha explícita."""
        total = 0.0
        missing: list[str] = []
        details: list[Dict[str, Any]] = []
        for row in self.open_positions():
            symbol = row["symbol"]
            try:
                mark = float(marks[symbol])
            except (KeyError, TypeError, ValueError):
                missing.append(symbol)
                continue
            if not math.isfinite(mark) or mark <= 0.0:
                missing.append(symbol)
                continue
            unrealized = (
                (mark - row["average_entry_price"]) * row["quantity"]
                if row["action"] == "buy"
                else (row["average_entry_price"] - mark) * row["quantity"]
            )
            total += unrealized
            details.append({**row, "mark": mark, "unrealized_pnl": unrealized})
        return {"unrealized_pnl": total, "positions": details, "missing_marks": missing, "complete": not missing}

    def reconcile_with_balances(self, balances: Dict[str, float], tolerance: float = 1e-8) -> Dict[str, Any]:
        """Compara o ledger com saldos da exchange sem fechar nada automaticamente.

        Um saldo maior pode incluir fundos não operados; um saldo menor é
        divergência crítica e deve bloquear novas entradas até revisão.
        """
        discrepancies: list[Dict[str, Any]] = []
        checked = 0
        tracked_assets: set[str] = set()
        for row in self.open_positions():
            base_asset = row["symbol"].replace("-", "/").split("/", 1)[0]
            tracked_assets.add(base_asset)
            try:
                exchange_quantity = float((balances or {}).get(base_asset, 0.0))
            except (TypeError, ValueError):
                exchange_quantity = 0.0
            checked += 1
            difference = exchange_quantity - row["quantity"]
            if abs(difference) > float(tolerance):
                discrepancies.append({
                    "symbol": row["symbol"],
                    "base_asset": base_asset,
                    "ledger_quantity": row["quantity"],
                    "exchange_quantity": exchange_quantity,
                    "difference": difference,
                    "severity": "critical" if difference < -float(tolerance) else "warning",
                })
        untracked = []
        for asset, raw_quantity in (balances or {}).items():
            if asset == "USDT" or asset in tracked_assets:
                continue
            try:
                quantity = float(raw_quantity)
            except (TypeError, ValueError):
                return {"status": "divergent", "checked": checked, "discrepancies": [{"severity": "critical", "reason": "invalid_exchange_balance", "base_asset": asset}], "untracked_holdings": []}
            if not math.isfinite(quantity) or quantity < 0:
                return {"status": "divergent", "checked": checked, "discrepancies": [{"severity": "critical", "reason": "invalid_exchange_balance", "base_asset": asset}], "untracked_holdings": []}
            if quantity > tolerance:
                untracked.append({"base_asset": asset, "exchange_quantity": quantity, "severity": "warning", "reason": "untracked_base_holding_not_operated"})
        return {
            "status": "ok" if not discrepancies else "divergent",
            "checked": checked,
            "discrepancies": discrepancies,
            "untracked_holdings": untracked,
        }

    def realized_pnl(self) -> float:
        rows = self.db_manager.get_open_position_ledger(self.account_id)
        return sum(float(row.realized_pnl) for row in rows)

    def realized_pnl_total(self) -> float:
        """Inclui posições fechadas, sem alterar o contrato legado acima."""
        session: Session = self.db_manager.SessionLocal()
        try:
            from sqlalchemy import func
            value = session.query(func.coalesce(func.sum(PositionFillV1.realized_pnl), 0.0)).filter(PositionFillV1.account_id == self.account_id).scalar()
            return float(value or 0.0)
        finally:
            session.close()

    def pnl_summary(self, marks: Dict[str, float]) -> Dict[str, Any]:
        unrealized = self.unrealized_pnl(marks)
        realized = self.realized_pnl_total()
        return {
            "realized_pnl": realized,
            "unrealized_pnl": unrealized["unrealized_pnl"],
            "net_pnl": realized + unrealized["unrealized_pnl"],
            "missing_marks": unrealized["missing_marks"],
            "complete": unrealized["complete"],
        }

import hashlib
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from infra.intent_identity import assert_same_intent, intent_identity

from database import (
    AIObservation,
    AccountState,
    BacktestRun,
    Base,
    DailyPNL,
    DataGap,
    DecisionSnapshot,
    Drawdown,
    EquityLedgerEvent,
    ExecutionHistory,
    KillSwitchEvent,
    MarketCandle,
    MarketCandleDataset,
    MarketPattern,
    MarketType,
    MonthlyPNL,
    NewsArticle,
    OrderBookSnapshot,
    OrderHistory,
    OrderIntent,
    OrderStatus,
    Position,
    PositionFillV1,
    PositionLedgerV1,
    ProtectionOrder,
    ReconciliationSnapshot,
    RuntimePositionState,
    SystemLog,
    Trade,
    TrendSnapshot,
    WeeklyPNL,
    WhaleActivity,
    utc_now,
)


class EquityLedgerError(RuntimeError):
    """Erro base para a captura audit-only do ledger."""


class EquityLedgerCaptureDisabled(EquityLedgerError):
    """A captura de eventos financeiros permanece opt-in."""


class EquityLedgerValidationError(ValueError):
    """O evento não atende ao contrato canônico do ledger v1."""


class EquityLedgerIdempotencyConflict(EquityLedgerError):
    """Uma chave de origem foi reutilizada com conteúdo financeiro diferente."""


class DecisionSnapshotConflictError(ValueError):
    """O mesmo snapshot_id não pode representar decisões/contexto diferentes."""


_EQUITY_LEDGER_EVENT_TYPES = {
    "balance_snapshot",
    "trade_fill",
    "fee",
    "funding",
    "cashflow",
    "reconciliation_adjustment",
}
_EQUITY_LEDGER_BALANCE_COMPONENTS = {"free", "locked", "total", "available", "equity", "margin"}

class DatabaseManager:
    def __init__(self, database_url: str, *, equity_ledger_capture_enabled: bool = False):
        if not isinstance(equity_ledger_capture_enabled, bool):
            raise TypeError("equity_ledger_capture_enabled precisa ser bool")
        self.database_url = database_url
        self.equity_ledger_capture_enabled = equity_ledger_capture_enabled
        engine_options = {"pool_pre_ping": True, "pool_recycle": 1800}
        if "sqlite" in database_url:
            engine_options["connect_args"] = {"check_same_thread": False}
        elif database_url.startswith("postgresql"):
            engine_options.update(
                pool_size=max(1, int(os.getenv("DB_POOL_SIZE", "5"))),
                max_overflow=max(0, int(os.getenv("DB_MAX_OVERFLOW", "10"))),
                pool_timeout=max(1, int(os.getenv("DB_POOL_TIMEOUT_SECONDS", "30"))),
                pool_recycle=max(60, int(os.getenv("DB_POOL_RECYCLE_SECONDS", "1800"))),
            )
        self.engine = create_engine(database_url, **engine_options)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def _enable_sqlite_recursive_triggers(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA recursive_triggers = ON")
                finally:
                    cursor.close()
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

    def set_equity_ledger_capture_enabled(self, enabled: bool) -> None:
        """Apply the independent audit capture gate before optional ledger writes."""
        if not isinstance(enabled, bool):
            raise TypeError("EQUITY_LEDGER_CAPTURE_ENABLED precisa ser bool")
        self.equity_ledger_capture_enabled = enabled

    @staticmethod
    def _ledger_datetime_utc(value: datetime) -> datetime:
        """SQLite drops timezone metadata; ledger datetimes are written as UTC."""
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def create_tables(self):
        if self.engine.dialect.name == "sqlite":
            if os.getenv("ENVIRONMENT", "development").strip().lower() in {"prod", "production"}:
                raise RuntimeError("SQLite/create_all não é permitido em produção; configure PostgreSQL e execute Alembic")
            # Compatibilidade histórica de desenvolvimento e testes locais.
            Base.metadata.create_all(self.engine)
            with self.engine.begin() as connection:
                connection.exec_driver_sql(
                    "CREATE TRIGGER IF NOT EXISTS trg_equity_ledger_v1_no_update "
                    "BEFORE UPDATE ON equity_ledger_v1 BEGIN "
                    "SELECT RAISE(ABORT, 'equity_ledger_v1 is append-only'); END"
                )
                connection.exec_driver_sql(
                    "CREATE TRIGGER IF NOT EXISTS trg_equity_ledger_v1_no_delete "
                    "BEFORE DELETE ON equity_ledger_v1 BEGIN "
                    "SELECT RAISE(ABORT, 'equity_ledger_v1 is append-only'); END"
                )
            return
        if self.engine.dialect.name != "postgresql":
            raise RuntimeError(f"Dialeto de banco não suportado para migrações: {self.engine.dialect.name}")
        from infra.db_migrations import upgrade_database

        upgrade_database(self.engine)

    def get_db(self):
        db = self.SessionLocal()
        try:
            yield db
        finally:
            db.close()

    # AccountState Operations
    def create_or_update_account_state(self, account_id: str, balance: float, initial_capital: float) -> AccountState:
        db = self.SessionLocal()
        account_state = db.query(AccountState).filter(AccountState.account_id == account_id).first()
        if account_state:
            account_state.balance = balance
            account_state.initial_capital = initial_capital
        else:
            account_state = AccountState(account_id=account_id, balance=balance, initial_capital=initial_capital)
            db.add(account_state)
        db.commit()
        db.refresh(account_state)
        db.close()
        return account_state

    def get_account_state(self, account_id: str) -> Optional[AccountState]:
        db = self.SessionLocal()
        account_state = db.query(AccountState).filter(AccountState.account_id == account_id).first()
        db.close()
        return account_state

    # Position Operations
    def create_position(self, account_id: str, symbol: str, market_type: MarketType, quantity: float, entry_price: float, current_price: float) -> Position:
        db = self.SessionLocal()
        position = Position(account_id=account_id, symbol=symbol, market_type=market_type, quantity=quantity, entry_price=entry_price, current_price=current_price)
        db.add(position)
        db.commit()
        db.refresh(position)
        db.close()
        return position

    def update_position(self, position_id: int, current_price: float, unrealized_pnl: float, realized_pnl: float, is_open: bool, close_time: Optional[datetime] = None) -> Optional[Position]:
        db = self.SessionLocal()
        position = db.query(Position).filter(Position.id == position_id).first()
        if position:
            position.current_price = current_price
            position.unrealized_pnl = unrealized_pnl
            position.realized_pnl = realized_pnl
            position.is_open = is_open
            position.close_time = close_time
            db.commit()
            db.refresh(position)
        db.close()
        return position

    def get_open_positions(self, account_id: str) -> List[Position]:
        db = self.SessionLocal()
        positions = db.query(Position).filter(Position.account_id == account_id, Position.is_open == True).all()
        db.close()
        return positions

    def close_position(self, account_id: str, symbol: str) -> Optional[Position]:
        db = self.SessionLocal()
        position = db.query(Position).filter(Position.account_id == account_id, Position.symbol == symbol, Position.is_open == True).first()
        if position:
            position.is_open = False
            position.close_time = utc_now()
            db.commit()
            db.refresh(position)
        db.close()
        return position

    # Runtime position state operations
    def upsert_runtime_position(self, account_id: str, state: Dict) -> RuntimePositionState:
        db = self.SessionLocal()
        position = db.query(RuntimePositionState).filter(
            RuntimePositionState.account_id == account_id,
            RuntimePositionState.symbol == state["symbol"],
        ).first()
        if position is None:
            position = RuntimePositionState(account_id=account_id, symbol=state["symbol"])
            db.add(position)
        for field in ("action", "quantity", "entry_price", "stop_loss", "take_profit", "breakeven_trigger", "order_id"):
            if field in state:
                setattr(position, field, state[field])
        position.is_open = True
        db.commit()
        db.refresh(position)
        db.close()
        return position

    def get_open_runtime_positions(self, account_id: str) -> List[RuntimePositionState]:
        db = self.SessionLocal()
        rows = db.query(RuntimePositionState).filter(
            RuntimePositionState.account_id == account_id,
            RuntimePositionState.is_open.is_(True),
        ).all()
        db.close()
        return rows

    def close_runtime_position(self, account_id: str, symbol: str) -> Optional[RuntimePositionState]:
        db = self.SessionLocal()
        position = db.query(RuntimePositionState).filter(
            RuntimePositionState.account_id == account_id,
            RuntimePositionState.symbol == symbol,
            RuntimePositionState.is_open.is_(True),
        ).first()
        if position:
            position.is_open = False
            db.commit()
            db.refresh(position)
        db.close()
        return position

    # B5 position ledger operations
    def get_open_position_ledger(self, account_id: str, symbol: Optional[str] = None) -> List[PositionLedgerV1]:
        db = self.SessionLocal()
        query = db.query(PositionLedgerV1).filter(
            PositionLedgerV1.account_id == account_id,
            PositionLedgerV1.status == "open",
        )
        if symbol is not None:
            query = query.filter(PositionLedgerV1.symbol == symbol)
        rows = query.order_by(PositionLedgerV1.opened_at.asc()).all()
        db.expunge_all()
        db.close()
        return rows

    def get_position_ledger(self, position_id: int) -> Optional[PositionLedgerV1]:
        db = self.SessionLocal()
        row = db.query(PositionLedgerV1).filter(PositionLedgerV1.id == int(position_id)).first()
        db.expunge_all() if row is not None else None
        db.close()
        return row

    def create_position_ledger(
        self,
        account_id: str,
        symbol: str,
        action: str,
        quantity: float,
        average_entry_price: float,
        fees_paid: float = 0.0,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        breakeven_trigger: Optional[float] = None,
        order_id: Optional[str] = None,
    ) -> PositionLedgerV1:
        db = self.SessionLocal()
        row = PositionLedgerV1(
            account_id=account_id,
            symbol=symbol,
            action=action,
            quantity=float(quantity),
            average_entry_price=float(average_entry_price),
            fees_paid=float(fees_paid),
            stop_loss=stop_loss,
            take_profit=take_profit,
            breakeven_trigger=breakeven_trigger,
            status="open",
            last_order_id=order_id,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        db.expunge(row)
        db.close()
        return row

    def update_position_ledger(self, position_id: int, **fields) -> Optional[PositionLedgerV1]:
        allowed = {
            "quantity", "average_entry_price", "fees_paid", "realized_pnl",
            "stop_loss", "take_profit", "breakeven_trigger", "status",
            "last_order_id", "closed_at", "updated_at",
        }
        db = self.SessionLocal()
        row = db.query(PositionLedgerV1).filter(PositionLedgerV1.id == int(position_id)).first()
        if row is None:
            db.close()
            return None
        for key, value in fields.items():
            if key in allowed:
                setattr(row, key, value)
        row.updated_at = utc_now()
        db.commit()
        db.refresh(row)
        db.expunge(row)
        db.close()
        return row

    def get_position_fill(self, fill_key: str) -> Optional[PositionFillV1]:
        db = self.SessionLocal()
        row = db.query(PositionFillV1).filter(PositionFillV1.fill_key == str(fill_key)).first()
        db.expunge_all() if row is not None else None
        db.close()
        return row

    def create_position_fill(
        self,
        fill_key: str,
        position_id: int,
        account_id: str,
        symbol: str,
        action: str,
        quantity: float,
        price: float,
        fee: float,
        realized_pnl: float,
        order_id: Optional[str] = None,
        client_order_id: Optional[str] = None,
        source: str = "exchange",
    ) -> PositionFillV1:
        db = self.SessionLocal()
        row = PositionFillV1(
            fill_key=str(fill_key),
            position_id=int(position_id),
            account_id=account_id,
            symbol=symbol,
            action=action,
            quantity=float(quantity),
            price=float(price),
            fee=float(fee),
            realized_pnl=float(realized_pnl),
            order_id=order_id,
            client_order_id=client_order_id,
            source=source,
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.query(PositionFillV1).filter(PositionFillV1.fill_key == str(fill_key)).first()
            db.expunge_all() if existing is not None else None
            db.close()
            return existing
        db.refresh(row)
        db.expunge(row)
        db.close()
        return row

    def get_position_fills(self, position_id: int) -> List[PositionFillV1]:
        db = self.SessionLocal()
        rows = db.query(PositionFillV1).filter(
            PositionFillV1.position_id == int(position_id)
        ).order_by(PositionFillV1.filled_at.asc(), PositionFillV1.id.asc()).all()
        db.expunge_all()
        db.close()
        return rows

    # PnL Operations
    @staticmethod
    def _day_bounds(timestamp: datetime) -> tuple[datetime, datetime]:
        start = datetime.combine(timestamp.date(), datetime.min.time())
        return start, start + timedelta(days=1)

    def create_pnl(self, account_id: str, symbol: str, pnl_value: float, timestamp: datetime) -> DailyPNL:
        db = self.SessionLocal()
        day_start, _ = self._day_bounds(timestamp)
        pnl_entry = DailyPNL(account_id=account_id, date=day_start, pnl=pnl_value)
        db.add(pnl_entry)
        db.commit()
        db.refresh(pnl_entry)
        db.close()
        return pnl_entry

    def get_pnl_history(self, account_id: str) -> List[DailyPNL]:
        db = self.SessionLocal()
        pnls = db.query(DailyPNL).filter(DailyPNL.account_id == account_id).order_by(DailyPNL.date.desc()).all()
        db.close()
        return pnls

    # Drawdown Operations
    def create_drawdown(self, account_id: str, drawdown_value: float, timestamp: datetime) -> Drawdown:
        db = self.SessionLocal()
        drawdown_entry = Drawdown(account_id=account_id, start_time=timestamp, peak_balance=0.0, trough_balance=0.0, max_drawdown_percentage=0.0, drawdown=drawdown_value) # Simplified
        db.add(drawdown_entry)
        db.commit()
        db.refresh(drawdown_entry)
        db.close()
        return drawdown_entry

    def get_drawdown_history(self, account_id: str) -> List[Drawdown]:
        db = self.SessionLocal()
        drawdowns = db.query(Drawdown).filter(Drawdown.account_id == account_id).order_by(Drawdown.start_time.desc()).all()
        db.close()
        return drawdowns

    # PNL Operations
    def create_or_update_daily_pnl(self, account_id: str, date: datetime, pnl: float, drawdown: float) -> DailyPNL:
        db = self.SessionLocal()
        day_start, day_end = self._day_bounds(date)
        daily_pnl = db.query(DailyPNL).filter(
            DailyPNL.account_id == account_id,
            DailyPNL.date >= day_start,
            DailyPNL.date < day_end,
        ).first()
        if daily_pnl:
            daily_pnl.pnl = pnl
            daily_pnl.drawdown = drawdown
        else:
            daily_pnl = DailyPNL(account_id=account_id, date=day_start, pnl=pnl, drawdown=drawdown)
            db.add(daily_pnl)
        db.commit()
        db.refresh(daily_pnl)
        db.close()
        return daily_pnl

    def get_daily_pnl(self, account_id: str, date: datetime) -> Optional[DailyPNL]:
        db = self.SessionLocal()
        day_start, day_end = self._day_bounds(date)
        daily_pnl = db.query(DailyPNL).filter(
            DailyPNL.account_id == account_id,
            DailyPNL.date >= day_start,
            DailyPNL.date < day_end,
        ).first()
        db.close()
        return daily_pnl

    def get_verified_risk_periods(self, account_id: str, as_of: datetime) -> Optional[Dict[str, object]]:
        """Deriva limites periódicos de evidência imutável, nunca de tabelas de P&L soltas.

        A equidade atual vem de um `balance_snapshot` do equity ledger; o P&L
        realizado vem de `position_fill_v1` (líquido de taxas) e os fluxos
        externos de eventos `cashflow`. Sem snapshot, com posição aberta ou com
        qualquer lacuna, retorna ``None`` e o RiskAI continua fail-closed.
        """
        if not isinstance(as_of, datetime):
            return None
        current = as_of.replace(tzinfo=timezone.utc) if as_of.tzinfo is None else as_of.astimezone(timezone.utc)
        day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = (current - timedelta(days=current.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        db = self.SessionLocal()
        try:
            snapshot = (
                db.query(EquityLedgerEvent)
                .filter(
                    EquityLedgerEvent.account_id == account_id,
                    EquityLedgerEvent.event_type == "balance_snapshot",
                    EquityLedgerEvent.balance_component == "equity",
                    EquityLedgerEvent.occurred_at <= current,
                )
                .order_by(EquityLedgerEvent.occurred_at.desc(), EquityLedgerEvent.id.desc())
                .first()
            )
            if snapshot is None:
                return None
            equity = float(snapshot.amount)
            if not math.isfinite(equity) or equity <= 0.0:
                return None
            open_positions = (
                db.query(PositionLedgerV1)
                .filter(PositionLedgerV1.account_id == account_id, PositionLedgerV1.status == "open")
                .count()
            )
            periods: Dict[str, object] = {}
            for name, start in (("daily", day_start), ("weekly", week_start), ("monthly", month_start)):
                fills = (
                    db.query(PositionFillV1)
                    .filter(
                        PositionFillV1.account_id == account_id,
                        PositionFillV1.filled_at >= start,
                        PositionFillV1.filled_at <= current,
                    )
                    .all()
                )
                realized = sum(float(fill.realized_pnl) for fill in fills)
                cashflows = (
                    db.query(EquityLedgerEvent)
                    .filter(
                        EquityLedgerEvent.account_id == account_id,
                        EquityLedgerEvent.event_type == "cashflow",
                        EquityLedgerEvent.occurred_at >= start,
                        EquityLedgerEvent.occurred_at <= current,
                    )
                    .all()
                )
                external = sum(float(event.amount) for event in cashflows)
                starting_equity = equity - realized - external
                if not math.isfinite(starting_equity) or starting_equity <= 0.0:
                    return None
                periods[name] = {
                    "period_start": start,
                    "starting_equity": starting_equity,
                    "realized_pnl": realized,
                    "unrealized_pnl": 0.0,
                    "fees_included": True,
                    "funding_included": True,
                    "external_flows": external,
                }
            return {
                "account_id": account_id,
                "source": "equity_ledger_v1",
                "complete": open_positions == 0,
                "fees_included": True,
                "funding_included": True,
                "external_flows_adjusted": True,
                "ledger_consistent": True,
                "updated_at": current,
                "equity": equity,
                **periods,
            }
        except Exception:
            return None
        finally:
            db.close()

    def get_verified_trade_returns(self, account_id: str, limit: int = 100) -> Optional[Dict[str, object]]:
        """Retorna None até existir ledger persistente de execuções fechadas auditável.

        As tabelas atuais não comprovam simultaneamente fills completos, custos,
        funding, retorno realizado, identidade única da execução e timestamp de
        fechamento. Sizing adaptativo não deve consumir arrays fornecidos por
        chamadores como se fossem histórico verificado.
        """
        return None

    def append_equity_ledger_event(
        self,
        *,
        account_id: str,
        source: str,
        source_event_id: str,
        line_no: int,
        event_type: str,
        asset: str,
        amount: Decimal | str,
        occurred_at: datetime,
        balance_component: Optional[str] = None,
        reference_type: Optional[str] = None,
        reference_id: Optional[str] = None,
    ) -> Dict[str, object]:
        """Append source-reported evidence only; this method never verifies or computes equity.

        Balance snapshots are observations (including valid zero values); all other
        event kinds are signed asset deltas. The source must provide a stable event
        ID and an aware timestamp. Raw provider payloads/credentials are not stored.
        """
        if not self.equity_ledger_capture_enabled:
            raise EquityLedgerCaptureDisabled("EQUITY_LEDGER_CAPTURE_ENABLED=false")

        if not all(isinstance(value, str) for value in (account_id, source, source_event_id, event_type, asset)):
            raise EquityLedgerValidationError("identificadores do evento devem ser strings")
        account = account_id.strip()
        provider = source.strip().lower()
        event_id = source_event_id.strip()
        kind = event_type.strip().lower()
        asset_code = asset.strip().upper()
        if not account or len(account) > 128:
            raise EquityLedgerValidationError("account_id ausente ou excede 128 caracteres")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", provider):
            raise EquityLedgerValidationError("source deve ser um identificador canônico em minúsculas")
        if not event_id or len(event_id) > 160 or any(ord(char) < 32 for char in event_id):
            raise EquityLedgerValidationError("source_event_id ausente, longo ou contém controles")
        if kind not in _EQUITY_LEDGER_EVENT_TYPES:
            raise EquityLedgerValidationError("event_type não suportado pelo ledger v1")
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,31}", asset_code):
            raise EquityLedgerValidationError("asset deve ser um código canônico de até 32 caracteres")
        if isinstance(line_no, bool) or not isinstance(line_no, int) or not 0 <= line_no <= 2_147_483_647:
            raise EquityLedgerValidationError("line_no deve estar entre 0 e 2147483647")

        if isinstance(amount, bool) or isinstance(amount, float) or not isinstance(amount, (Decimal, str)):
            raise EquityLedgerValidationError("amount deve ser Decimal ou string decimal; float não é aceito")
        try:
            exact_amount = amount if isinstance(amount, Decimal) else Decimal(amount.strip())
        except (InvalidOperation, AttributeError) as exc:
            raise EquityLedgerValidationError("amount não é decimal válido") from exc
        if not exact_amount.is_finite() or abs(exact_amount) >= Decimal("1e20"):
            raise EquityLedgerValidationError("amount fora do intervalo NUMERIC(38,18)")
        canonical_amount = format(exact_amount, "f")
        if "." in canonical_amount:
            canonical_amount = canonical_amount.rstrip("0").rstrip(".")
        if canonical_amount in {"", "-0", "+0"}:
            canonical_amount = "0"
        scale = len(canonical_amount.partition(".")[2])
        if scale > 18:
            raise EquityLedgerValidationError("amount excede escala de 18 casas decimais")

        if not isinstance(occurred_at, datetime) or occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise EquityLedgerValidationError("occurred_at precisa incluir timezone explícito")
        occurred_utc = occurred_at.astimezone(timezone.utc)
        is_snapshot = kind == "balance_snapshot"
        if balance_component is not None and not isinstance(balance_component, str):
            raise EquityLedgerValidationError("balance_component deve ser string")
        component = balance_component.strip().lower() if balance_component is not None else None
        component = component or None
        if is_snapshot:
            if component not in _EQUITY_LEDGER_BALANCE_COMPONENTS:
                raise EquityLedgerValidationError("balance_snapshot requer componente reconhecido")
        elif component is not None or exact_amount == 0:
            raise EquityLedgerValidationError("eventos delta exigem amount não zero e sem balance_component")
        if (reference_type is not None and not isinstance(reference_type, str)) or (
            reference_id is not None and not isinstance(reference_id, str)
        ):
            raise EquityLedgerValidationError("reference_type/reference_id devem ser strings")
        ref_type = reference_type.strip().lower() if reference_type is not None else None
        ref_id = reference_id.strip() if reference_id is not None else None
        ref_type = ref_type or None
        ref_id = ref_id or None
        if (
            bool(ref_type) != bool(ref_id)
            or (ref_type and not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", ref_type))
            or (ref_id and (len(ref_id) > 160 or any(ord(char) < 32 for char in ref_id)))
        ):
            raise EquityLedgerValidationError("reference_type/reference_id devem ser fornecidos em par válido")

        amount_basis = "balance" if is_snapshot else "delta"
        canonical_payload = {
            "version": "equity_ledger_v1",
            "account_id": account,
            "source": provider,
            "source_event_id": event_id,
            "line_no": line_no,
            "event_type": kind,
            "asset": asset_code,
            "amount": canonical_amount,
            "amount_basis": amount_basis,
            "balance_component": component,
            "occurred_at": occurred_utc.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "reference_type": ref_type,
            "reference_id": ref_id,
        }
        canonical_sha256 = hashlib.sha256(
            json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        values = {
            **{key: value for key, value in canonical_payload.items() if key != "version"},
            "amount": exact_amount,
            "occurred_at": occurred_utc,
            "recorded_at": datetime.now(timezone.utc),
            "canonical_sha256": canonical_sha256,
        }

        if self.engine.dialect.name == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as dialect_insert
        elif self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as dialect_insert
        else:
            raise RuntimeError("equity_ledger_v1 aceita somente SQLite de teste ou PostgreSQL")

        db = self.SessionLocal()
        try:
            statement = dialect_insert(EquityLedgerEvent).values(**values).on_conflict_do_nothing(
                index_elements=["account_id", "source", "source_event_id", "line_no"]
            )
            result = db.execute(statement)
            if result.rowcount not in {0, 1}:
                raise EquityLedgerError("resultado de escrita do ledger indeterminado; transação revertida")
            row = (
                db.query(EquityLedgerEvent)
                .filter(
                    EquityLedgerEvent.account_id == account,
                    EquityLedgerEvent.source == provider,
                    EquityLedgerEvent.source_event_id == event_id,
                    EquityLedgerEvent.line_no == line_no,
                )
                .one_or_none()
            )
            if row is None:
                raise EquityLedgerError("evento inserido/duplicado não pôde ser relido")
            if row.canonical_sha256 != canonical_sha256:
                raise EquityLedgerIdempotencyConflict(
                    "chave de origem reutilizada com conteúdo diferente; evidência não sobrescrita"
                )
            if row.amount != exact_amount:
                raise EquityLedgerValidationError(
                    "o banco não preservou amount exatamente; captura revertida para evitar arredondamento"
                )
            status = "inserted" if result.rowcount == 1 else "duplicate"
            result_payload = {
                "status": status,
                "id": row.id,
                "account_id": row.account_id,
                "source": row.source,
                "source_event_id": row.source_event_id,
                "line_no": row.line_no,
                "canonical_sha256": row.canonical_sha256,
            }
            db.commit()
            return result_payload
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def list_equity_ledger_events(self, account_id: str, *, limit: int = 100, offset: int = 0) -> List[Dict[str, object]]:
        """Return bounded audit evidence in recording order; no balance aggregation."""
        account = account_id.strip() if isinstance(account_id, str) else ""
        if not account or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("account_id obrigatório; limit deve estar entre 1 e 500")
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 1_000_000:
            raise ValueError("offset deve ser inteiro entre 0 e 1000000")
        db = self.SessionLocal()
        try:
            rows = (
                db.query(EquityLedgerEvent)
                .filter(EquityLedgerEvent.account_id == account)
                .order_by(EquityLedgerEvent.recorded_at.asc(), EquityLedgerEvent.id.asc())
                .offset(offset)
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": row.id,
                    "account_id": row.account_id,
                    "source": row.source,
                    "source_event_id": row.source_event_id,
                    "line_no": row.line_no,
                    "event_type": row.event_type,
                    "asset": row.asset,
                    "amount": row.amount,
                    "amount_basis": row.amount_basis,
                    "balance_component": row.balance_component,
                    "occurred_at": self._ledger_datetime_utc(row.occurred_at),
                    "recorded_at": self._ledger_datetime_utc(row.recorded_at),
                    "reference_type": row.reference_type,
                    "reference_id": row.reference_id,
                    "canonical_sha256": row.canonical_sha256,
                }
                for row in rows
            ]
        finally:
            db.close()

    # News and trend persistence
    def create_news_article(self, article: Dict[str, object], symbol: Optional[str] = None) -> NewsArticle:
        with self.SessionLocal() as db:
            provider = str(article.get("provider") or article.get("source") or "unknown")
            title = str(article.get("title") or "Untitled")
            url = str(article.get("url") or "")
            external_id = hashlib.sha256(f"{provider}|{url}|{title}".encode("utf-8")).hexdigest()
            existing = db.query(NewsArticle).filter(NewsArticle.external_id == external_id).first()
            if existing:
                existing.sentiment_score = float(article.get("sentiment_score") or 0.0)
                db.commit()
                db.refresh(existing)
                return existing
            published_at = article.get("time_published")
            if isinstance(published_at, str):
                try:
                    published_at = datetime.fromisoformat(published_at.replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    published_at = None
            news_article = NewsArticle(
                external_id=external_id,
                provider=provider,
                symbol=symbol or article.get("ticker"),
                title=title,
                summary=str(article.get("summary") or ""),
                url=url,
                published_at=published_at,
                sentiment_score=float(article.get("sentiment_score") or 0.0),
                metadata_json={key: value for key, value in article.items() if key not in {"title", "summary", "url", "sentiment_score"}},
            )
            db.add(news_article)
            db.commit()
            db.refresh(news_article)
            return news_article

    def create_trend_snapshot(self, trend: Dict[str, object]) -> TrendSnapshot:
        with self.SessionLocal() as db:
            provider = str(trend.get("provider") or trend.get("source") or "unknown")
            symbol = str(trend.get("symbol") or "unknown")
            trend_score = float(trend.get("trend_score") or 0.0)
            market_cap_rank = trend.get("market_cap_rank")
            price_change_24h = trend.get("price_change_24h")
            metadata = dict(trend)
            existing = db.query(TrendSnapshot).filter(
                TrendSnapshot.provider == provider,
                TrendSnapshot.symbol == symbol,
                TrendSnapshot.trend_score == trend_score,
                TrendSnapshot.market_cap_rank == market_cap_rank,
                TrendSnapshot.price_change_24h == price_change_24h,
            ).order_by(TrendSnapshot.observed_at.desc()).first()
            if existing and existing.metadata_json == metadata:
                existing.observed_at = utc_now()
                db.commit()
                db.refresh(existing)
                return existing
            snapshot = TrendSnapshot(
                provider=provider,
                symbol=symbol,
                trend_score=trend_score,
                market_cap_rank=market_cap_rank,
                price_change_24h=price_change_24h,
                metadata_json=metadata,
            )
            db.add(snapshot)
            db.commit()
            db.refresh(snapshot)
            return snapshot

    # AI shadow observations
    def create_ai_observation(self, observation: Dict[str, object]) -> AIObservation:
        db = self.SessionLocal()
        record = AIObservation(
            symbol=str(observation.get("symbol") or "unknown"),
            observed_at=observation.get("observed_at") if isinstance(observation.get("observed_at"), datetime) else utc_now(),
            mode=str(observation.get("mode") or "shadow"),
            action=str(observation.get("action") or "hold"),
            candidate_action=str(observation.get("candidate_action") or "hold"),
            confidence=float(observation.get("confidence") or 0.0),
            model_action=str(observation.get("model_action") or "hold"),
            model_confidence=float(observation.get("model_confidence") or 0.0),
            market_signal_action=str(observation.get("market_signal_action") or "hold"),
            market_signal_confidence=float(observation.get("market_signal_confidence") or 0.0),
            price=float(observation.get("price") or 0.0),
            news_sentiment=float(observation.get("news_sentiment") or 0.0),
            trend_score=float(observation.get("trend_score") or 0.0),
            event_blocked=bool(observation.get("event_blocked", False)),
            risk_valid=bool(observation.get("risk_valid", False)),
            decision_latency_ms=float(observation.get("decision_latency_ms") or 0.0),
            news_latency_ms=float(observation.get("news_latency_ms") or 0.0),
            forward_return=observation.get("forward_return"),
            outcome_label=observation.get("outcome_label"),
            metadata_json=dict(observation.get("metadata_json") or {}),
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        db.close()
        return record

    def get_ai_observations(self, symbol: Optional[str] = None, limit: int = 1000) -> List[AIObservation]:
        db = self.SessionLocal()
        query = db.query(AIObservation)
        if symbol:
            query = query.filter(AIObservation.symbol == symbol)
        observations = query.order_by(AIObservation.observed_at.desc()).limit(max(1, min(int(limit), 10000))).all()
        db.close()
        return observations

    def update_ai_observation_outcome(
        self,
        observation_id: int,
        forward_return: float,
        outcome_label: int,
        after_context: Optional[Dict[str, object]] = None,
    ) -> Optional[AIObservation]:
        db = self.SessionLocal()
        record = db.query(AIObservation).filter(AIObservation.id == int(observation_id)).first()
        if record:
            record.forward_return = float(forward_return)
            record.outcome_label = int(outcome_label)
            if after_context:
                metadata = dict(record.metadata_json or {})
                metadata.update(after_context)
                record.metadata_json = metadata
            db.commit()
            db.refresh(record)
        db.close()
        return record

    def create_decision_snapshot(self, snapshot: Dict[str, object]) -> DecisionSnapshot:
        supplied_observed_at = isinstance(snapshot.get("observed_at"), datetime)
        observed_at = snapshot.get("observed_at") if isinstance(snapshot.get("observed_at"), datetime) else utc_now()
        observed_at = observed_at.astimezone(timezone.utc).replace(tzinfo=None) if observed_at.tzinfo else observed_at
        symbol = str(snapshot.get("symbol") or "unknown")
        before_context = self._json_safe(dict(snapshot.get("before_context") or {}))
        snapshot_id = str(snapshot.get("snapshot_id") or hashlib.sha256(
            f"{symbol}:{observed_at.isoformat()}:{snapshot.get('action', 'hold')}".encode("utf-8")
        ).hexdigest()[:32])
        db = self.SessionLocal()
        try:
            record = db.query(DecisionSnapshot).filter(DecisionSnapshot.snapshot_id == snapshot_id).first()
            immutable = {
                "symbol": symbol, "timeframe": str(snapshot.get("timeframe") or "1h"),
                "mode": str(snapshot.get("mode") or "shadow"), "observed_at": observed_at.isoformat(),
                "action": str(snapshot.get("action") or "hold"),
                "candidate_action": str(snapshot.get("candidate_action") or "hold"),
                "confidence": float(snapshot.get("confidence") or 0.0),
                "dataset_path": snapshot.get("dataset_path"), "dataset_sha256": snapshot.get("dataset_sha256"),
                "feature_hash": snapshot.get("feature_hash"), "before_context": before_context,
            }
            if record is None:
                record = DecisionSnapshot(
                    snapshot_id=snapshot_id,
                    symbol=symbol,
                    timeframe=str(snapshot.get("timeframe") or "1h"),
                    mode=str(snapshot.get("mode") or "shadow"),
                    observed_at=observed_at,
                    dataset_path=(str(snapshot["dataset_path"]) if snapshot.get("dataset_path") else None),
                    dataset_sha256=(str(snapshot["dataset_sha256"]) if snapshot.get("dataset_sha256") else None),
                    feature_hash=(str(snapshot["feature_hash"]) if snapshot.get("feature_hash") else None),
                    action=str(snapshot.get("action") or "hold"),
                    candidate_action=str(snapshot.get("candidate_action") or "hold"),
                    confidence=float(snapshot.get("confidence") or 0.0),
                    gate_status=str(snapshot.get("gate_status") or "blocked"),
                    before_context_json=before_context,
                    after_context_json=self._json_safe(dict(snapshot.get("after_context") or {})) if snapshot.get("after_context") else None,
                )
                db.add(record)
            else:
                existing = {
                    "symbol": record.symbol, "timeframe": record.timeframe, "mode": record.mode,
                    "observed_at": record.observed_at.isoformat(), "action": record.action,
                    "candidate_action": record.candidate_action, "confidence": float(record.confidence or 0.0),
                    "dataset_path": record.dataset_path, "dataset_sha256": record.dataset_sha256,
                    "feature_hash": record.feature_hash, "before_context": record.before_context_json or {},
                }
                if not supplied_observed_at:
                    immutable.pop("observed_at")
                    existing.pop("observed_at")
                if json.dumps(existing, sort_keys=True, ensure_ascii=False) != json.dumps(self._json_safe(immutable), sort_keys=True, ensure_ascii=False):
                    raise DecisionSnapshotConflictError("snapshot_id já existe com conteúdo imutável diferente")
            db.commit()
            db.refresh(record)
            return record
        finally:
            db.close()

    def update_decision_snapshot_after(self, snapshot_id: str, after_context: Dict[str, object]) -> Optional[DecisionSnapshot]:
        db = self.SessionLocal()
        try:
            record = db.query(DecisionSnapshot).filter(DecisionSnapshot.snapshot_id == str(snapshot_id)).first()
            if record is not None:
                record.after_context_json = self._json_safe(dict(after_context or {}))
                db.commit()
                db.refresh(record)
            return record
        finally:
            db.close()

    def get_decision_snapshot(self, snapshot_id: str) -> Optional[Dict[str, object]]:
        """Read-only trace lookup; no update, execution or credential resolution."""
        db = self.SessionLocal()
        try:
            row = db.query(DecisionSnapshot).filter(DecisionSnapshot.snapshot_id == str(snapshot_id)).first()
            if row is None:
                return None
            return {
                "snapshot_id": row.snapshot_id, "symbol": row.symbol, "timeframe": row.timeframe,
                "mode": row.mode, "observed_at": row.observed_at.isoformat() if row.observed_at else None,
                "dataset_path": row.dataset_path, "dataset_sha256": row.dataset_sha256,
                "feature_hash": row.feature_hash, "action": row.action, "candidate_action": row.candidate_action,
                "confidence": row.confidence, "gate_status": row.gate_status,
                "before_context": row.before_context_json or {}, "after_context": row.after_context_json or {},
                "refined_decision": (row.before_context_json or {}).get("refined_decision"),
                "execution_authorized": False, "orders_sent": 0,
            }
        finally:
            db.close()

    def list_decision_snapshots(self, symbol: Optional[str] = None, limit: int = 100) -> List[Dict[str, object]]:
        db = self.SessionLocal()
        try:
            query = db.query(DecisionSnapshot)
            if symbol:
                query = query.filter(DecisionSnapshot.symbol == symbol)
            rows = query.order_by(DecisionSnapshot.observed_at.desc()).limit(max(1, min(int(limit), 1000))).all()
            return [
                {
                    "snapshot_id": row.snapshot_id,
                    "symbol": row.symbol,
                    "timeframe": row.timeframe,
                    "mode": row.mode,
                    "observed_at": row.observed_at.isoformat() if row.observed_at else None,
                    "dataset_path": row.dataset_path,
                    "dataset_sha256": row.dataset_sha256,
                    "feature_hash": row.feature_hash,
                    "action": row.action,
                    "candidate_action": row.candidate_action,
                    "confidence": row.confidence,
                    "gate_status": row.gate_status,
                    "before_context": row.before_context_json or {},
                    "after_context": row.after_context_json or {},
                    "refined_decision": (row.before_context_json or {}).get("refined_decision"),
                }
                for row in rows
            ]
        finally:
            db.close()

    def record_feed_incidents(
        self,
        source: str,
        symbol: str,
        timeframe: str,
        incidents: List[Dict[str, object]],
    ) -> int:
        """Abre/atualiza incidentes ativos e resolve os que deixaram de ocorrer."""
        db = self.SessionLocal()
        try:
            rows = db.query(DataGap).filter(
                DataGap.source == str(source),
                DataGap.symbol == str(symbol),
                DataGap.timeframe == str(timeframe),
                DataGap.status == "open",
            ).all()
            outage_kinds = {"feed_unavailable", "market_quote_unavailable", "order_book_unavailable"}

            def incident_key(kind: str, gap_start: datetime):
                return (kind, None if kind in outage_kinds else gap_start)

            existing = {}
            for row in rows:
                kind = str((row.details_json or {}).get("kind", "feed_incident"))
                key = incident_key(kind, row.gap_start)
                existing.setdefault(key, row)

            active_keys = set()
            now = utc_now()
            for incident in incidents:
                kind = str(incident.get("kind") or "feed_incident")
                gap_start = self._parse_datetime(incident.get("gap_start"))
                gap_end = self._parse_datetime(incident.get("gap_end")) if incident.get("gap_end") else now
                key = incident_key(kind, gap_start)
                active_keys.add(key)
                details = self._json_safe({"kind": kind, **dict(incident.get("details") or {})})
                row = existing.get(key)
                if row is None:
                    row = DataGap(
                        source=str(source),
                        symbol=str(symbol),
                        timeframe=str(timeframe),
                        gap_start=gap_start,
                        gap_end=gap_end,
                        detected_at=now,
                        status="open",
                        details_json=details,
                    )
                    db.add(row)
                else:
                    row.gap_end = gap_end
                    row.details_json = details

            for key, row in existing.items():
                if key not in active_keys:
                    row.status = "resolved"
                    row.gap_end = now
                    row.details_json = self._json_safe({
                        **dict(row.details_json or {}),
                        "resolved_at": now.isoformat(),
                    })
            db.commit()
            return len(incidents)
        finally:
            db.close()

    def list_data_gaps(
        self,
        symbol: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, object]]:
        db = self.SessionLocal()
        try:
            query = db.query(DataGap)
            if symbol:
                query = query.filter(DataGap.symbol == str(symbol))
            if status:
                query = query.filter(DataGap.status == str(status))
            rows = query.order_by(DataGap.detected_at.desc()).limit(max(1, min(int(limit), 5000))).all()
            return [
                {
                    "id": row.id,
                    "source": row.source,
                    "symbol": row.symbol,
                    "timeframe": row.timeframe,
                    "gap_start": row.gap_start.isoformat() if row.gap_start else None,
                    "gap_end": row.gap_end.isoformat() if row.gap_end else None,
                    "detected_at": row.detected_at.isoformat() if row.detected_at else None,
                    "status": row.status,
                    "details": row.details_json or {},
                }
                for row in rows
            ]
        finally:
            db.close()

    def upsert_market_candles(self, candles: List[Dict[str, object]]) -> int:
        """Persist normalized candles idempotently, isolated to this call's Session."""
        if not candles:
            return 0

        rows = []
        rows_by_key = {}
        for item in candles:
            timestamp = item.get("timestamp")
            if isinstance(timestamp, str):
                timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if not isinstance(timestamp, datetime):
                raise ValueError("candle timestamp must be a datetime or ISO-8601 string")
            timestamp = timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp.astimezone(timezone.utc)
            row = {
                "source": str(item["source"]).strip().lower(),
                "asset_class": str(item["asset_class"]).strip().lower(),
                "symbol": str(item["symbol"]).strip().upper(),
                "timeframe": str(item["timeframe"]).strip().lower(),
                "timestamp": timestamp.replace(tzinfo=None),
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": float(item["volume"]),
                "volume_status": str(item.get("volume_status", "reported")),
                "created_at": utc_now(),
            }
            if not row["source"] or not row["asset_class"] or not row["symbol"] or not row["timeframe"]:
                raise ValueError("candle source, asset_class, symbol and timeframe are required")
            if any(not math.isfinite(row[key]) for key in ("open", "high", "low", "close", "volume")):
                raise ValueError("candle values must be finite")
            if min(row["open"], row["high"], row["low"], row["close"]) <= 0 or row["volume"] < 0:
                raise ValueError("candle prices must be positive and volume non-negative")
            if row["low"] > min(row["open"], row["close"]) or row["high"] < max(row["open"], row["close"]) or row["low"] > row["high"]:
                raise ValueError("candle OHLC bounds are inconsistent")
            row_key = tuple(row[key] for key in ("source", "asset_class", "symbol", "timeframe", "timestamp"))
            previous = rows_by_key.get(row_key)
            if previous is not None:
                value_columns = ("open", "high", "low", "close", "volume", "volume_status")
                if any(previous[column] != row[column] for column in value_columns):
                    raise ValueError("duplicate candle key has conflicting values")
                continue
            rows_by_key[row_key] = row
            rows.append(row)

        if self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as dialect_insert
        elif self.engine.dialect.name == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as dialect_insert
        else:
            raise RuntimeError(f"Unsupported candle upsert dialect: {self.engine.dialect.name}")

        key_columns = [MarketCandle.source, MarketCandle.asset_class, MarketCandle.symbol, MarketCandle.timeframe, MarketCandle.timestamp]
        mutable_columns = ("open", "high", "low", "close", "volume", "volume_status")
        db = self.SessionLocal()
        try:
            for offset in range(0, len(rows), 50):
                chunk = rows[offset : offset + 50]
                statement = dialect_insert(MarketCandle).values(chunk)
                updates = {name: getattr(statement.excluded, name) for name in mutable_columns}
                db.execute(statement.on_conflict_do_update(index_elements=key_columns, set_=updates))
            db.commit()
            return len(rows)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def register_market_candle_dataset(self, record: Dict[str, object]) -> int:
        """Persist verified metadata; never replace a known dataset's hash silently."""
        required = ("source", "asset_class", "symbol", "timeframe", "provider", "provider_symbol",
                    "dataset_sha256", "manifest_path", "source_url", "price_unit", "quote_status",
                    "volume_unit", "row_count", "first_timestamp", "last_timestamp", "certification")
        if any(key not in record for key in required):
            raise ValueError("incomplete_dataset_provenance")
        row = {key: record[key] for key in required}
        for key in ("source", "asset_class", "symbol", "timeframe"):
            row[key] = str(row[key]).strip()
        if not re.fullmatch(r"[a-f0-9]{64}", str(row["dataset_sha256"])):
            raise ValueError("invalid_dataset_sha256")
        for key in ("first_timestamp", "last_timestamp"):
            if not isinstance(row[key], datetime):
                raise ValueError("invalid_dataset_timestamp")
            if row[key].tzinfo is not None:
                row[key] = row[key].astimezone(timezone.utc).replace(tzinfo=None)
        if row["first_timestamp"] > row["last_timestamp"] or int(row["row_count"]) < 1:
            raise ValueError("invalid_dataset_bounds")
        row["ingested_at"] = utc_now()
        if self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as dialect_insert
        elif self.engine.dialect.name == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as dialect_insert
        else:
            raise RuntimeError("unsupported_dataset_dialect")
        db = self.SessionLocal()
        try:
            statement = dialect_insert(MarketCandleDataset).values(row)
            key = [MarketCandleDataset.symbol, MarketCandleDataset.timeframe,
                   MarketCandleDataset.source, MarketCandleDataset.asset_class]
            statement = statement.on_conflict_do_update(
                index_elements=key, set_={"ingested_at": statement.excluded.ingested_at},
                where=MarketCandleDataset.dataset_sha256 == statement.excluded.dataset_sha256,
            )
            if db.execute(statement).rowcount != 1:
                raise ValueError("dataset_provenance_hash_conflict")
            db.commit()
            return 1
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def persist_order_book_snapshot(
        self,
        source: str,
        symbol: str,
        order_book: Dict[str, object],
        observed_at: Optional[datetime] = None,
        retention_days: int = 7,
        min_interval_seconds: int = 60,
    ) -> Optional[int]:
        """Persiste depth real limitado por cadência e remove dados expirados."""
        observed = self._parse_datetime(observed_at) if observed_at is not None else utc_now()
        keep_days = max(1, min(int(retention_days), 365))
        min_interval = max(1, int(min_interval_seconds))
        db = self.SessionLocal()
        try:
            cutoff = observed - timedelta(days=keep_days)
            db.query(OrderBookSnapshot).filter(OrderBookSnapshot.observed_at < cutoff).delete(synchronize_session=False)
            previous = db.query(OrderBookSnapshot).filter(
                OrderBookSnapshot.source == str(source),
                OrderBookSnapshot.symbol == str(symbol),
            ).order_by(OrderBookSnapshot.observed_at.desc()).first()
            if previous is not None and (observed - previous.observed_at).total_seconds() < min_interval:
                db.commit()
                return None
            row = OrderBookSnapshot(
                source=str(source),
                symbol=str(symbol),
                observed_at=observed,
                bids_json=self._json_safe(list(order_book.get("bids") or [])),
                asks_json=self._json_safe(list(order_book.get("asks") or [])),
                last_update_id=(str(order_book["last_update_id"]) if order_book.get("last_update_id") is not None else None),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return int(row.id)
        finally:
            db.close()

    def list_order_book_snapshots(self, symbol: str, limit: int = 100) -> List[Dict[str, object]]:
        db = self.SessionLocal()
        try:
            rows = db.query(OrderBookSnapshot).filter(
                OrderBookSnapshot.symbol == str(symbol),
            ).order_by(OrderBookSnapshot.observed_at.desc()).limit(max(1, min(int(limit), 5000))).all()
            return [
                {
                    "id": row.id,
                    "source": row.source,
                    "symbol": row.symbol,
                    "observed_at": row.observed_at.isoformat(),
                    "bids": row.bids_json or [],
                    "asks": row.asks_json or [],
                    "last_update_id": row.last_update_id,
                }
                for row in rows
            ]
        finally:
            db.close()

    def get_unlabeled_ai_observations(self, symbol: Optional[str] = None, limit: int = 1000) -> List[AIObservation]:
        db = self.SessionLocal()
        query = db.query(AIObservation).filter(AIObservation.outcome_label.is_(None))
        if symbol:
            query = query.filter(AIObservation.symbol == symbol)
        records = query.order_by(AIObservation.observed_at.asc()).limit(max(1, min(int(limit), 10000))).all()
        db.close()
        return records

    # Market pattern memory
    def create_market_pattern(self, pattern: Dict[str, object]) -> MarketPattern:
        db = self.SessionLocal()
        record = MarketPattern(
            symbol=str(pattern.get("symbol") or "unknown"),
            strategy=str(pattern.get("strategy") or "pullback"),
            observed_at=pattern.get("observed_at") if isinstance(pattern.get("observed_at"), datetime) else utc_now(),
            pattern_type=str(pattern.get("pattern_type") or "pullback"),
            signature_json=dict(pattern.get("signature_json") or {}),
            entry_price=float(pattern.get("entry_price") or 0.0),
            atr=float(pattern.get("atr") or 0.0),
            outcome_atr=(float(pattern["outcome_atr"]) if pattern.get("outcome_atr") is not None else None),
            outcome_label=(int(pattern["outcome_label"]) if pattern.get("outcome_label") is not None else None),
            sample_size=max(1, int(pattern.get("sample_size") or 1)),
            source_observation_id=(int(pattern["source_observation_id"]) if pattern.get("source_observation_id") is not None else None),
            metadata_json=dict(pattern.get("metadata_json") or {}),
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        db.close()
        return record

    def get_market_patterns(self, symbol: Optional[str] = None, strategy: Optional[str] = None, limit: int = 5000) -> List[MarketPattern]:
        db = self.SessionLocal()
        query = db.query(MarketPattern)
        if symbol:
            query = query.filter(MarketPattern.symbol == symbol)
        if strategy:
            query = query.filter(MarketPattern.strategy == strategy)
        records = query.order_by(MarketPattern.observed_at.desc()).limit(max(1, min(int(limit), 10000))).all()
        db.close()
        return records

    # OrderHistory Operations
    def create_order_history(self, account_id: str, order_id: str, symbol: str, market_type: MarketType, action: str, order_type: str, price: Optional[float], quantity: Optional[float], status: OrderStatus, metadata_json: Optional[dict] = None) -> OrderHistory:
        db = self.SessionLocal()
        order_history = OrderHistory(account_id=account_id, order_id=order_id, symbol=symbol, market_type=market_type, action=action, order_type=order_type, price=price, quantity=quantity, status=status, metadata_json=metadata_json)
        db.add(order_history)
        db.commit()
        db.refresh(order_history)
        db.close()
        return order_history

    def update_order_status(self, order_id: str, status: OrderStatus) -> Optional[OrderHistory]:
        db = self.SessionLocal()
        order_history = db.query(OrderHistory).filter(OrderHistory.order_id == order_id).first()
        if order_history:
            order_history.status = status
            db.commit()
            db.refresh(order_history)
        db.close()
        return order_history

    def get_order_history(self, account_id: str) -> List[OrderHistory]:
        db = self.SessionLocal()
        orders = db.query(OrderHistory).filter(OrderHistory.account_id == account_id).order_by(OrderHistory.timestamp.desc()).all()
        db.close()
        return orders

    # ExecutionHistory Operations
    def create_execution_history(self, account_id: str, execution_id: str, order_id: str, symbol: str, market_type: MarketType, action: str, filled_price: float, filled_quantity: float, commission: float, metadata_json: Optional[dict] = None) -> ExecutionHistory:
        db = self.SessionLocal()
        execution_history = ExecutionHistory(account_id=account_id, execution_id=execution_id, order_id=order_id, symbol=symbol, market_type=market_type, action=action, filled_price=filled_price, filled_quantity=filled_quantity, commission=commission, metadata_json=metadata_json)
        db.add(execution_history)
        db.commit()
        db.refresh(execution_history)
        db.close()
        return execution_history

    def get_execution_history(self, account_id: str) -> List[ExecutionHistory]:
        db = self.SessionLocal()
        executions = db.query(ExecutionHistory).filter(ExecutionHistory.account_id == account_id).order_by(ExecutionHistory.timestamp.desc()).all()
        db.close()
        return executions

    # SystemLog Operations
    def create_system_log(self, level: str, message: str, module: str, account_id: Optional[str] = None) -> SystemLog:
        db = self.SessionLocal()
        system_log = SystemLog(level=level, message=message, module=module, account_id=account_id)
        db.add(system_log)
        db.commit()
        db.refresh(system_log)
        db.close()
        return system_log

    def get_system_logs(self, account_id: str = None) -> List[SystemLog]:
        db = self.SessionLocal()
        if account_id:
            logs = db.query(SystemLog).filter(SystemLog.account_id == account_id).order_by(SystemLog.timestamp.desc()).all()
        else:
            logs = db.query(SystemLog).order_by(SystemLog.timestamp.desc()).all()
        db.close()
        return logs

    # Utility for PNL calculations (simplified for now)
    def calculate_pnl_metrics(self, account_id: str, end_date: datetime) -> Dict[str, float]:
        db = self.SessionLocal()
        # Placeholder for actual PNL, drawdown, etc. calculation logic
        # This would involve querying trades, positions, etc.
        total_pnl = 0.0
        current_balance = self.get_account_state(account_id).balance if self.get_account_state(account_id) else 0.0
        initial_capital = self.get_account_state(account_id).initial_capital if self.get_account_state(account_id) else 0.0

        if initial_capital > 0:
            total_pnl = current_balance - initial_capital

        # Simplified drawdown calculation
        drawdown = 0.0 # This needs proper implementation based on historical balance

        db.close()
        return {"total_pnl": total_pnl, "drawdown": drawdown}


    # Order intent, reconciliation and protection operations
    @staticmethod
    def _intent_dict(intent: OrderIntent) -> Dict:
        return {
            "client_order_id": intent.client_order_id,
            "account_id": intent.account_id,
            "symbol": intent.symbol,
            "action": intent.action,
            "order_type": intent.order_type,
            "quantity": intent.quantity,
            "price": intent.price,
            "status": intent.status,
            "exchange_order_id": intent.exchange_order_id,
            "attempts": intent.attempts,
            "last_error": intent.last_error,
        }

    def reserve_order_intent(self, account_id: str, client_order_id: str, order_data: Dict) -> Dict:
        intent_identity(account_id, order_data)
        with self.SessionLocal() as db:
            intent = db.query(OrderIntent).filter(OrderIntent.client_order_id == client_order_id).first()
            if intent is None:
                safe_payload = {
                    key: (value.value if hasattr(value, "value") else value)
                    for key, value in dict(order_data).items()
                }
                intent = OrderIntent(
                    account_id=account_id,
                    client_order_id=client_order_id,
                    symbol=str(order_data["symbol"]),
                    action=str(order_data["action"]).lower(),
                    order_type=str(order_data.get("order_type", "market")).lower(),
                    quantity=float(order_data["quantity"]),
                    price=float(order_data["price"]) if order_data.get("price") is not None else None,
                    payload_json=safe_payload,
                )
                db.add(intent)
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    intent = db.query(OrderIntent).filter(OrderIntent.client_order_id == client_order_id).first()
                    if intent is None:
                        raise
                db.refresh(intent)
            result = self._intent_dict(intent)
            assert_same_intent(result, account_id, order_data)
            return result

    def update_order_intent(self, client_order_id: str, **changes) -> Optional[Dict]:
        db = self.SessionLocal()
        try:
            intent = db.query(OrderIntent).filter(OrderIntent.client_order_id == client_order_id).first()
            if intent is None:
                return None
            allowed = {"status", "exchange_order_id", "attempts", "last_error", "payload_json"}
            for key, value in changes.items():
                if key in allowed:
                    setattr(intent, key, value)
            db.commit()
            db.refresh(intent)
            return self._intent_dict(intent)
        finally:
            db.close()

    def get_order_intent(self, client_order_id: str) -> Optional[Dict]:
        db = self.SessionLocal()
        try:
            intent = db.query(OrderIntent).filter(OrderIntent.client_order_id == client_order_id).first()
            return self._intent_dict(intent) if intent else None
        finally:
            db.close()

    def list_open_order_intents(self, account_id: str) -> List[Dict]:
        db = self.SessionLocal()
        try:
            rows = db.query(OrderIntent).filter(
                OrderIntent.account_id == account_id,
                OrderIntent.status.in_(["reserved", "submitted", "pending", "open", "partially_filled"]),
            ).all()
            return [self._intent_dict(row) for row in rows]
        finally:
            db.close()

    def create_reconciliation_snapshot(self, account_id: str, status: str, payload: Dict) -> Dict:
        db = self.SessionLocal()
        try:
            snapshot = ReconciliationSnapshot(
                account_id=account_id,
                status=status,
                open_orders_count=int(payload.get("open_orders_count", 0)),
                positions_count=int(payload.get("positions_count", 0)),
                payload_json=payload,
            )
            db.add(snapshot)
            db.commit()
            db.refresh(snapshot)
            return {"id": snapshot.id, "account_id": account_id, "status": status, **payload}
        finally:
            db.close()

    def upsert_protection_order(self, account_id: str, protection: Dict) -> Dict:
        db = self.SessionLocal()
        try:
            row = db.query(ProtectionOrder).filter(ProtectionOrder.client_order_id == protection["client_order_id"]).first()
            if row is None:
                row = ProtectionOrder(account_id=account_id, client_order_id=protection["client_order_id"])
                db.add(row)
            for key in ("parent_client_order_id", "exchange_order_id", "symbol", "action", "order_type", "quantity", "stop_price", "limit_price", "status"):
                if key in protection:
                    setattr(row, key, protection[key])
            db.commit()
            db.refresh(row)
            return {"id": row.id, "account_id": row.account_id, "client_order_id": row.client_order_id, "parent_client_order_id": row.parent_client_order_id, "exchange_order_id": row.exchange_order_id, "symbol": row.symbol, "action": row.action, "order_type": row.order_type, "quantity": row.quantity, "stop_price": row.stop_price, "limit_price": row.limit_price, "status": row.status}
        finally:
            db.close()

    def list_active_protection_orders(self, account_id: str, parent_client_order_id: Optional[str] = None) -> List[Dict]:
        db = self.SessionLocal()
        try:
            query = db.query(ProtectionOrder).filter(ProtectionOrder.account_id == account_id, ProtectionOrder.status.in_(["pending", "open", "partially_filled"]))
            if parent_client_order_id:
                query = query.filter(ProtectionOrder.parent_client_order_id == parent_client_order_id)
            rows = query.all()
            return [{"client_order_id": row.client_order_id, "parent_client_order_id": row.parent_client_order_id, "exchange_order_id": row.exchange_order_id, "symbol": row.symbol, "action": row.action, "order_type": row.order_type, "quantity": row.quantity, "stop_price": row.stop_price, "limit_price": row.limit_price, "status": row.status} for row in rows]
        finally:
            db.close()

    def update_protection_order(self, client_order_id: str, **changes) -> Optional[Dict]:
        db = self.SessionLocal()
        try:
            row = db.query(ProtectionOrder).filter(ProtectionOrder.client_order_id == client_order_id).first()
            if row is None:
                return None
            for key in ("exchange_order_id", "status"):
                if key in changes:
                    setattr(row, key, changes[key])
            db.commit()
            db.refresh(row)
            return {"client_order_id": row.client_order_id, "exchange_order_id": row.exchange_order_id, "status": row.status}
        finally:
            db.close()

    def record_kill_switch(self, account_id: str, enabled: bool, reason: str, actor: str = "system") -> Dict:
        db = self.SessionLocal()
        try:
            row = KillSwitchEvent(account_id=account_id, enabled=enabled, reason=reason, actor=actor)
            db.add(row)
            db.commit()
            db.refresh(row)
            return {"id": row.id, "account_id": account_id, "enabled": enabled, "reason": reason, "actor": actor}
        finally:
            db.close()

    def get_latest_kill_switch(self, account_id: str) -> Optional[Dict]:
        with self.SessionLocal() as db:
            row = (
                db.query(KillSwitchEvent.enabled, KillSwitchEvent.id)
                .filter(KillSwitchEvent.account_id == account_id)
                .order_by(KillSwitchEvent.created_at.desc().nullslast(), KillSwitchEvent.id.desc())
                .limit(1).first()
            )
            return {"enabled": bool(row.enabled), "event_id": row.id} if row else None

    @staticmethod
    def _json_safe(value):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if isinstance(value, dict):
            return {str(key): DatabaseManager._json_safe(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [DatabaseManager._json_safe(item) for item in value]
        return value

    @staticmethod
    def _parse_datetime(value: object) -> datetime:
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                pass
        return utc_now()

    def create_backtest_run(
        self,
        run_id: str,
        symbol: str,
        timeframe: str,
        dataset_path: str,
        dataset_sha256: str,
        result: Dict,
        configuration: Optional[Dict] = None,
        mode: str = "historical",
    ) -> Dict:
        """Grava uma execução histórica sem alterar modelos ou habilitar ordens."""
        db = self.SessionLocal()
        try:
            safe_result = self._json_safe(dict(result))
            existing = db.query(BacktestRun).filter(BacktestRun.run_id == run_id).first()
            if existing is None:
                existing = BacktestRun(run_id=run_id, symbol=symbol, timeframe=timeframe, mode=mode, dataset_path=dataset_path, dataset_sha256=dataset_sha256)
                db.add(existing)
            existing.start_time = self._parse_datetime(result.get("start_date"))
            existing.end_time = self._parse_datetime(result.get("end_date"))
            existing.status = str(result.get("status", "completed"))
            existing.initial_capital = result.get("initial_capital")
            existing.final_capital = result.get("final_capital")
            existing.total_pnl = result.get("total_pnl")
            existing.return_pct = result.get("return_pct")
            existing.sharpe_ratio = result.get("sharpe_ratio")
            existing.maximum_drawdown = result.get("maximum_drawdown", result.get("max_drawdown"))
            existing.trades_executed = int(result.get("trades_executed", 0) or 0)
            existing.configuration_json = self._json_safe(configuration or {})
            existing.result_json = safe_result
            db.commit()
            db.refresh(existing)
            return {"run_id": existing.run_id, "id": existing.id, "symbol": existing.symbol, "status": existing.status}
        finally:
            db.close()

    def list_backtest_runs(self, symbol: Optional[str] = None, limit: int = 100) -> List[Dict]:
        db = self.SessionLocal()
        try:
            query = db.query(BacktestRun)
            if symbol:
                query = query.filter(BacktestRun.symbol == symbol)
            rows = query.order_by(BacktestRun.created_at.desc()).limit(max(1, min(int(limit), 1000))).all()
            return [
                {
                    "run_id": row.run_id,
                    "symbol": row.symbol,
                    "timeframe": row.timeframe,
                    "mode": row.mode,
                    "dataset_path": row.dataset_path,
                    "dataset_sha256": row.dataset_sha256,
                    "start_time": row.start_time.isoformat() if row.start_time else None,
                    "end_time": row.end_time.isoformat() if row.end_time else None,
                    "status": row.status,
                    "initial_capital": row.initial_capital,
                    "final_capital": row.final_capital,
                    "total_pnl": row.total_pnl,
                    "return_pct": row.return_pct,
                    "sharpe_ratio": row.sharpe_ratio,
                    "maximum_drawdown": row.maximum_drawdown,
                    "trades_executed": row.trades_executed,
                }
                for row in rows
            ]
        finally:
            db.close()

    def list_protection_history(self, account_id: str, parent_client_order_id: Optional[str] = None) -> List[Dict]:
        """Histórico para gerar IDs determinísticos, inclusive após cancelamento."""
        db = self.SessionLocal()
        try:
            query = db.query(ProtectionOrder).filter(ProtectionOrder.account_id == account_id)
            if parent_client_order_id:
                query = query.filter(ProtectionOrder.parent_client_order_id == parent_client_order_id)
            return [{"client_order_id": row.client_order_id, "parent_client_order_id": row.parent_client_order_id, "exchange_order_id": row.exchange_order_id, "symbol": row.symbol, "action": row.action, "order_type": row.order_type, "quantity": row.quantity, "stop_price": row.stop_price, "limit_price": row.limit_price, "status": row.status} for row in query.order_by(ProtectionOrder.id).all()]
        finally:
            db.close()

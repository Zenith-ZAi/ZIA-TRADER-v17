from sqlalchemy import (
    Boolean,
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    JSON,
    Numeric,
    String,
    Text,
    text as _text,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
)
from sqlalchemy.orm import DeclarativeBase
from datetime import datetime, timezone
import enum
import os
from uuid import uuid4

class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    """Retorna UTC sem tzinfo para compatibilidade com DateTime legado do schema."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _canonical_uuid_check(column: str = "id") -> str:
    remaining = column
    for character in "0123456789abcdef-":
        remaining = f"replace({remaining}, '{character}', '')"
    return (
        f"length({column}) = 36 AND lower({column}) = {column} "
        f"AND substr({column}, 9, 1) = '-' AND substr({column}, 14, 1) = '-' "
        f"AND substr({column}, 19, 1) = '-' AND substr({column}, 24, 1) = '-' "
        f"AND length({remaining}) = 0"
    )


class MarketType(enum.Enum):
    CRYPTO = "crypto"
    FOREX = "forex"
    INDICES = "indices"
    STOCKS = "stocks"

class OrderStatus(enum.Enum):
    PENDING = "pending"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    CANCELED = "canceled"
    REJECTED = "rejected"

class AccountState(Base):
    __tablename__ = 'account_state'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, unique=True, nullable=False)
    balance = Column(Float, default=0.0)
    initial_capital = Column(Float, default=0.0)
    last_updated = Column(DateTime, default=utc_now, onupdate=utc_now)

class Position(Base):
    __tablename__ = 'positions'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    symbol = Column(String, nullable=False)
    market_type = Column(Enum(MarketType), nullable=False)
    quantity = Column(Float, nullable=False)
    entry_price = Column(Float, nullable=False)
    current_price = Column(Float, nullable=False)
    unrealized_pnl = Column(Float, default=0.0)
    realized_pnl = Column(Float, default=0.0)
    is_open = Column(Boolean, default=True)
    open_time = Column(DateTime, default=utc_now)
    close_time = Column(DateTime)

class RuntimePositionState(Base):
    __tablename__ = 'runtime_position_state'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    symbol = Column(String, nullable=False)
    action = Column(String, nullable=False)
    quantity = Column(Float, nullable=False)
    entry_price = Column(Float, nullable=False)
    stop_loss = Column(Float)
    take_profit = Column(Float)
    breakeven_trigger = Column(Float)
    order_id = Column(String)
    is_open = Column(Boolean, default=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class DailyPNL(Base):
    __tablename__ = 'daily_pnl'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    date = Column(DateTime, nullable=False)
    pnl = Column(Float, default=0.0)
    drawdown = Column(Float, default=0.0)

class WeeklyPNL(Base):
    __tablename__ = 'weekly_pnl'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    week_start_date = Column(DateTime, nullable=False)
    pnl = Column(Float, default=0.0)
    drawdown = Column(Float, default=0.0)

class MonthlyPNL(Base):
    __tablename__ = 'monthly_pnl'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    month_start_date = Column(DateTime, nullable=False)
    pnl = Column(Float, default=0.0)
    drawdown = Column(Float, default=0.0)

class Drawdown(Base):
    __tablename__ = 'drawdowns'
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    start_time = Column(DateTime, default=utc_now)
    end_time = Column(DateTime)
    peak_balance = Column(Float, nullable=False)
    trough_balance = Column(Float, nullable=False)
    max_drawdown_percentage = Column(Float, nullable=False)
    drawdown = Column(Float, nullable=False, default=0.0)

class OrderHistory(Base):
    __tablename__ = 'order_history'
    __table_args__ = (Index("ix_order_history_symbol_timestamp", "symbol", "timestamp"),)
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    order_id = Column(String, unique=True, nullable=False)
    symbol = Column(String, nullable=False)
    market_type = Column(Enum(MarketType), nullable=False)
    action = Column(String, nullable=False)
    order_type = Column(String, nullable=False)
    price = Column(Float)
    quantity = Column(Float)
    status = Column(Enum(OrderStatus), nullable=False)
    timestamp = Column(DateTime, default=utc_now)
    metadata_json = Column(JSON)

class ExecutionHistory(Base):
    __tablename__ = 'execution_history'
    __table_args__ = (Index("ix_execution_history_symbol_timestamp", "symbol", "timestamp"),)
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    execution_id = Column(String, unique=True, nullable=False)
    order_id = Column(String, nullable=False)
    symbol = Column(String, nullable=False)
    market_type = Column(Enum(MarketType), nullable=False)
    action = Column(String, nullable=False)
    filled_price = Column(Float, nullable=False)
    filled_quantity = Column(Float, nullable=False)
    commission = Column(Float, default=0.0)
    timestamp = Column(DateTime, default=utc_now)
    metadata_json = Column(JSON)


class EquityLedgerEvent(Base):
    """Immutable, audit-only event evidence; never a risk or execution source."""
    __tablename__ = "equity_ledger_v1"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "source", "source_event_id", "line_no",
            name="uq_equity_ledger_v1_event_identity",
        ),
        CheckConstraint(
            "event_type IN ('balance_snapshot', 'trade_fill', 'fee', 'funding', 'cashflow', 'reconciliation_adjustment')",
            name="ck_equity_ledger_v1_event_type",
        ),
        CheckConstraint(
            "(event_type = 'balance_snapshot' AND amount_basis = 'balance' AND balance_component IS NOT NULL) "
            "OR (event_type <> 'balance_snapshot' AND amount_basis = 'delta' AND balance_component IS NULL AND amount <> 0)",
            name="ck_equity_ledger_v1_amount_semantics",
        ),
        CheckConstraint(
            "balance_component IS NULL OR length(trim(balance_component)) > 0",
            name="ck_equity_ledger_v1_component_nonempty",
        ),
        CheckConstraint("line_no >= 0", name="ck_equity_ledger_v1_line_no"),
        CheckConstraint(
            "length(trim(account_id)) > 0 AND length(trim(source)) > 0 "
            "AND length(trim(source_event_id)) > 0 AND length(trim(asset)) > 0",
            name="ck_equity_ledger_v1_identity_nonempty",
        ),
        CheckConstraint(
            "length(canonical_sha256) = 64",
            name="ck_equity_ledger_v1_hash_length",
        ),
        Index("ix_equity_ledger_v1_account_occurred", "account_id", "occurred_at", "id"),
    )
    id = Column(Integer, primary_key=True)
    account_id = Column(String(128), nullable=False)
    source = Column(String(64), nullable=False)
    source_event_id = Column(String(160), nullable=False)
    line_no = Column(Integer, nullable=False, default=0)
    event_type = Column(String(32), nullable=False)
    asset = Column(String(32), nullable=False)
    amount = Column(Numeric(38, 18), nullable=False)
    amount_basis = Column(String(8), nullable=False)
    balance_component = Column(String(16))
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False)
    reference_type = Column(String(32))
    reference_id = Column(String(160))
    canonical_sha256 = Column(String(64), nullable=False)


class Trade(Base):
    __tablename__ = 'trades'
    __table_args__ = (Index("ix_trades_symbol_timestamp", "symbol", "timestamp"),)
    id = Column(Integer, primary_key=True)
    symbol = Column(String, nullable=False)
    market_type = Column(Enum(MarketType), nullable=False)
    action = Column(String, nullable=False)
    price = Column(Float, nullable=False)
    quantity = Column(Float, nullable=False)
    confidence = Column(Float)
    timestamp = Column(DateTime, default=utc_now)
    metadata_json = Column(JSON)

class WhaleActivity(Base):
    __tablename__ = 'whale_activity'
    id = Column(Integer, primary_key=True)
    symbol = Column(String, nullable=False)
    volume = Column(Float, nullable=False)
    sentiment = Column(String)
    timestamp = Column(DateTime, default=utc_now)

class NewsArticle(Base):
    __tablename__ = 'news_articles'
    id = Column(Integer, primary_key=True)
    external_id = Column(String, unique=True, nullable=False)
    provider = Column(String, nullable=False)
    symbol = Column(String, nullable=True)
    title = Column(String, nullable=False)
    summary = Column(String)
    url = Column(String)
    published_at = Column(DateTime)
    sentiment_score = Column(Float, default=0.0)
    metadata_json = Column(JSON)
    created_at = Column(DateTime, default=utc_now)


class TrendSnapshot(Base):
    __tablename__ = 'trend_snapshots'
    id = Column(Integer, primary_key=True)
    provider = Column(String, nullable=False)
    symbol = Column(String, nullable=False)
    trend_score = Column(Float, default=0.0)
    market_cap_rank = Column(Integer)
    price_change_24h = Column(Float)
    observed_at = Column(DateTime, default=utc_now)
    metadata_json = Column(JSON)


class AIObservation(Base):
    __tablename__ = 'ai_observations'
    __table_args__ = (Index("ix_ai_observations_symbol_observed_at", "symbol", "observed_at"),)
    id = Column(Integer, primary_key=True)
    symbol = Column(String, nullable=False, index=True)
    observed_at = Column(DateTime, default=utc_now, index=True)
    mode = Column(String, nullable=False, default="shadow")
    action = Column(String, nullable=False, default="hold")
    candidate_action = Column(String, nullable=False, default="hold")
    confidence = Column(Float, default=0.0)
    model_action = Column(String, nullable=False, default="hold")
    model_confidence = Column(Float, default=0.0)
    market_signal_action = Column(String, nullable=False, default="hold")
    market_signal_confidence = Column(Float, default=0.0)
    price = Column(Float, default=0.0)
    news_sentiment = Column(Float, default=0.0)
    trend_score = Column(Float, default=0.0)
    event_blocked = Column(Boolean, default=False)
    risk_valid = Column(Boolean, default=False)
    decision_latency_ms = Column(Float, default=0.0)
    news_latency_ms = Column(Float, default=0.0)
    forward_return = Column(Float, nullable=True)
    outcome_label = Column(Integer, nullable=True)
    metadata_json = Column(JSON)


class MarketPattern(Base):
    __tablename__ = 'market_patterns'
    id = Column(Integer, primary_key=True)
    symbol = Column(String, nullable=False, index=True)
    strategy = Column(String, nullable=False, default="pullback")
    observed_at = Column(DateTime, default=utc_now, index=True)
    pattern_type = Column(String, nullable=False, default="pullback")
    signature_json = Column(JSON, nullable=False, default=dict)
    entry_price = Column(Float, default=0.0)
    atr = Column(Float, default=0.0)
    outcome_atr = Column(Float, nullable=True)
    outcome_label = Column(Integer, nullable=True)
    sample_size = Column(Integer, default=1)
    source_observation_id = Column(Integer, nullable=True)
    metadata_json = Column(JSON)


class SystemLog(Base):
    __tablename__ = 'system_logs'
    id = Column(Integer, primary_key=True)
    level = Column(String)
    account_id = Column(String, nullable=True)
    message = Column(String)
    module = Column(String)
    timestamp = Column(DateTime, default=utc_now)


class PasskeyCredential(Base):
    """Public WebAuthn key material only; one non-replaceable credential per env user."""
    __tablename__ = "passkey_credentials"
    __table_args__ = (UniqueConstraint("username", name="uq_passkey_credentials_username"),)
    credential_id = Column(LargeBinary, primary_key=True, nullable=False)
    username = Column(String(256), nullable=False, index=True)
    public_key = Column(LargeBinary, nullable=False)
    sign_count = Column(BigInteger, nullable=False, default=0)
    transports = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    last_used_at = Column(DateTime(timezone=True), nullable=True)


class PasskeyChallenge(Base):
    """Single-use, short-lived WebAuthn challenge shared across API workers via SQL."""
    __tablename__ = "passkey_challenges"
    __table_args__ = (CheckConstraint("ceremony IN ('registration', 'authentication')", name="ck_passkey_challenges_ceremony"),)
    challenge_hash = Column(LargeBinary, primary_key=True, nullable=False)
    challenge = Column(LargeBinary, nullable=False)
    username = Column(String(256), nullable=False, index=True)
    ceremony = Column(String(16), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

def get_engine(database_url: str):
    engine = create_engine(database_url)
    configure_sqlite_engine(engine)
    return engine

def get_session_local(engine):
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db(engine):
    if engine.dialect.name == "sqlite":
        if os.getenv("ENVIRONMENT", "development").strip().lower() in {"prod", "production"}:
            raise RuntimeError("SQLite/create_all não é permitido em produção; configure PostgreSQL e execute Alembic")
        configure_sqlite_engine(engine)
        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")
            connection.exec_driver_sql("PRAGMA recursive_triggers = ON")
        Base.metadata.create_all(engine)
        install_sqlite_append_only_guards(engine)
        return
    if engine.dialect.name != "postgresql":
        raise RuntimeError(f"Dialeto de banco não suportado para migrações: {engine.dialect.name}")
    from infra.db_migrations import upgrade_database

    upgrade_database(engine)


_SQLITE_APPEND_ONLY_TABLES = (
    "equity_ledger_v1",
    "ledger_scope_v1",
    "ledger_coverage_manifest_v1",
    "ledger_balance_snapshot_v1",
    "ledger_fact_v1",
    "ledger_period_closure_v1",
)


def configure_sqlite_engine(engine):
    """Enable SQLite FK and recursive-trigger enforcement on every pooled connection."""
    if engine.dialect.name != "sqlite":
        return
    if not getattr(engine, "_zia_sqlite_integrity_configured", False):
        def _enable_sqlite_integrity(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys = ON")
                cursor.execute("PRAGMA recursive_triggers = ON")
            finally:
                cursor.close()

        event.listen(engine, "connect", _enable_sqlite_integrity)
        engine._zia_sqlite_integrity_configured = True


def install_sqlite_append_only_guards(engine):
    """Install development/test SQLite guards for every ledger evidence table present."""
    if engine.dialect.name != "sqlite":
        return
    existing_tables = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        for table in _SQLITE_APPEND_ONLY_TABLES:
            if table not in existing_tables:
                continue
            connection.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS trg_{table}_no_update "
                f"BEFORE UPDATE ON {table} BEGIN "
                "SELECT RAISE(ABORT, 'ledger evidence is append-only'); END"
            )
            connection.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS trg_{table}_no_delete "
                f"BEFORE DELETE ON {table} BEGIN "
                "SELECT RAISE(ABORT, 'ledger evidence is append-only'); END"
            )


class OrderIntent(Base):
    """Intenção local idempotente antes e durante o envio à exchange."""
    __tablename__ = "order_intents"
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False, index=True)
    client_order_id = Column(String, unique=True, nullable=False, index=True)
    symbol = Column(String, nullable=False)
    action = Column(String, nullable=False)
    order_type = Column(String, nullable=False, default="market")
    quantity = Column(Float, nullable=False)
    price = Column(Float)
    status = Column(String, nullable=False, default="reserved")
    exchange_order_id = Column(String)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String)
    payload_json = Column(JSON)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ReconciliationSnapshot(Base):
    __tablename__ = "reconciliation_snapshots"
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False, index=True)
    status = Column(String, nullable=False)
    open_orders_count = Column(Integer, default=0)
    positions_count = Column(Integer, default=0)
    payload_json = Column(JSON)
    observed_at = Column(DateTime, default=utc_now, index=True)


class ProtectionOrder(Base):
    __tablename__ = "protection_orders"
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False, index=True)
    parent_client_order_id = Column(String, nullable=False, index=True)
    client_order_id = Column(String, unique=True, nullable=False)
    exchange_order_id = Column(String)
    symbol = Column(String, nullable=False)
    action = Column(String, nullable=False)
    order_type = Column(String, nullable=False)
    quantity = Column(Float, nullable=False)
    stop_price = Column(Float)
    limit_price = Column(Float)
    status = Column(String, nullable=False, default="pending")
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class KillSwitchEvent(Base):
    __tablename__ = "kill_switch_events"
    id = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False, index=True)
    enabled = Column(Boolean, nullable=False, default=True)
    reason = Column(String, nullable=False)
    actor = Column(String, nullable=False, default="system")
    created_at = Column(DateTime, default=utc_now, index=True)


class BacktestRun(Base):
    """Registro auditável de uma execução histórica, sem promover modelos automaticamente."""
    __tablename__ = "backtest_runs"
    id = Column(Integer, primary_key=True)
    run_id = Column(String, unique=True, nullable=False, index=True)
    symbol = Column(String, nullable=False, index=True)
    timeframe = Column(String, nullable=False, default="1h")
    mode = Column(String, nullable=False, default="historical")
    dataset_path = Column(String, nullable=False)
    dataset_sha256 = Column(String, nullable=False)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    status = Column(String, nullable=False, default="completed")
    initial_capital = Column(Float)
    final_capital = Column(Float)
    total_pnl = Column(Float)
    return_pct = Column(Float)
    sharpe_ratio = Column(Float)
    maximum_drawdown = Column(Float)
    trades_executed = Column(Integer, default=0)
    configuration_json = Column(JSON)
    result_json = Column(JSON)
    created_at = Column(DateTime, default=utc_now, index=True)


class DecisionSnapshot(Base):
    """Contexto imutável de uma decisão para paridade live, shadow e replay."""
    __tablename__ = "decision_snapshots"
    __table_args__ = (Index("ix_decision_snapshots_symbol_timeframe_observed_at", "symbol", "timeframe", "observed_at"),)
    id = Column(Integer, primary_key=True)
    snapshot_id = Column(String, unique=True, nullable=False, index=True)
    symbol = Column(String, nullable=False, index=True)
    timeframe = Column(String, nullable=False, default="1h")
    mode = Column(String, nullable=False, default="shadow")
    observed_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    dataset_path = Column(String)
    dataset_sha256 = Column(String)
    feature_hash = Column(String)
    action = Column(String, nullable=False, default="hold")
    candidate_action = Column(String, nullable=False, default="hold")
    confidence = Column(Float, default=0.0)
    gate_status = Column(String, nullable=False, default="blocked")
    before_context_json = Column(JSON, nullable=False, default=dict)
    after_context_json = Column(JSON)
    created_at = Column(DateTime, default=utc_now, index=True)


class MarketCandle(Base):
    """OHLCV keyed by provider and market identity; reimports are idempotent."""
    __tablename__ = "market_candles"
    __table_args__ = (
        Index("ix_market_candles_symbol_timeframe_timestamp", "symbol", "timeframe", "timestamp"),
    )
    symbol = Column(String(64), primary_key=True, nullable=False)
    timeframe = Column(String(16), primary_key=True, nullable=False)
    timestamp = Column(DateTime, primary_key=True, nullable=False)
    source = Column(String(64), primary_key=True, nullable=False, default="unknown")
    asset_class = Column(String(16), primary_key=True, nullable=False, default="unknown", server_default="unknown")
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Float, nullable=False)
    volume_status = Column(String(24), nullable=False, default="reported", server_default="reported")
    created_at = Column(DateTime, nullable=False, default=utc_now)


class MarketCandleDataset(Base):
    """B16 provenance metadata; no prices, credentials or execution authority."""
    __tablename__ = "market_candle_datasets_v1"
    symbol = Column(String(64), primary_key=True, nullable=False)
    timeframe = Column(String(16), primary_key=True, nullable=False)
    source = Column(String(64), primary_key=True, nullable=False)
    asset_class = Column(String(16), primary_key=True, nullable=False)
    provider = Column(String(128), nullable=False)
    provider_symbol = Column(String(64), nullable=False)
    dataset_sha256 = Column(String(64), nullable=False)
    manifest_path = Column(String(256), nullable=False)
    source_url = Column(String(512), nullable=False)
    price_unit = Column(String(24), nullable=False)
    quote_status = Column(String(96), nullable=False)
    volume_unit = Column(String(128), nullable=False)
    row_count = Column(Integer, nullable=False)
    first_timestamp = Column(DateTime, nullable=False)
    last_timestamp = Column(DateTime, nullable=False)
    certification = Column(String(256), nullable=False)
    ingested_at = Column(DateTime, nullable=False, default=utc_now)


class ModelRegistry(Base):
    """Metadados auditáveis de artefatos; não promove modelos nem altera o gate hold."""
    __tablename__ = "model_registry"
    id = Column(Integer, primary_key=True)
    model_name = Column(String(128), nullable=False)
    version = Column(String(128), nullable=False, unique=True)
    artifact_sha256 = Column(String(64), nullable=False)
    dataset_sha256 = Column(String(64))
    metrics_oos_json = Column(JSON, nullable=False, default=dict)
    training_config_json = Column(JSON, nullable=False, default=dict)
    status = Column(String(32), nullable=False, default="candidate")
    registered_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    __table_args__ = (Index("ix_model_registry_name_status", "model_name", "status"),)


class ModelMetric(Base):
    """Métricas versionadas por split/regime para acompanhar avaliação fora da amostra."""
    __tablename__ = "model_metrics"
    id = Column(Integer, primary_key=True)
    model_version = Column(String(128), ForeignKey("model_registry.version", ondelete="RESTRICT"), nullable=False)
    metric_name = Column(String(64), nullable=False)
    regime = Column(String(64), nullable=False, default="all")
    split = Column(String(32), nullable=False, default="oos")
    metric_value = Column(Float, nullable=False)
    measured_at = Column(DateTime, nullable=False, default=utc_now)
    __table_args__ = (Index("ix_model_metrics_version_regime_time", "model_version", "regime", "measured_at"),)


class DataGap(Base):
    """Gap/staleness de feed registrado sem autorizar sinais com dados inválidos."""
    __tablename__ = "data_gaps"
    id = Column(Integer, primary_key=True)
    source = Column(String(64), nullable=False)
    symbol = Column(String(64), nullable=False)
    timeframe = Column(String(16), nullable=False)
    gap_start = Column(DateTime, nullable=False)
    gap_end = Column(DateTime)
    detected_at = Column(DateTime, nullable=False, default=utc_now)
    status = Column(String(32), nullable=False, default="open")
    details_json = Column(JSON, nullable=False, default=dict)
    __table_args__ = (Index("ix_data_gaps_symbol_timeframe_detected_at", "symbol", "timeframe", "detected_at"),)


class OrderBookSnapshot(Base):
    """Snapshot bruto de depth para auditoria; não participa de execução de ordens."""
    __tablename__ = "order_book_snapshots"
    id = Column(Integer, primary_key=True)
    source = Column(String(64), nullable=False)
    symbol = Column(String(64), nullable=False)
    observed_at = Column(DateTime, nullable=False, index=True)
    bids_json = Column(JSON, nullable=False, default=list)
    asks_json = Column(JSON, nullable=False, default=list)
    last_update_id = Column(String(128))
    created_at = Column(DateTime, nullable=False, default=utc_now)
    __table_args__ = (Index("ix_order_book_snapshots_symbol_observed_at", "symbol", "observed_at"),)


class AdminAuditLog(Base):
    """Registro aditivo de ações administrativas; não guarda segredos ou credenciais."""
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    actor = Column(String(128), nullable=False)
    action = Column(String(128), nullable=False)
    target_type = Column(String(64), nullable=False)
    target_id = Column(String(128))
    correlation_id = Column(String(128))
    details_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    __table_args__ = (Index("ix_audit_log_actor_created_at", "actor", "created_at"),)


class TenantV1(Base):
    """Tenant identity for the additive client-scope foundation.

    The identifier is deliberately stored as a canonical UUID string so the
    same metadata and migration work on SQLite and PostgreSQL.  This table is
    identity metadata only; it is not an authorization policy or an order
    permission grant.
    """

    __tablename__ = "tenant_v1"
    __table_args__ = (
        CheckConstraint(
            "length(id) = 36 AND lower(id) = id "
            "AND substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' "
            "AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'",
            name="ck_tenant_v1_id_canonical_uuid",
        ),
        CheckConstraint("length(trim(name)) > 0", name="ck_tenant_v1_name_nonempty"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_tenant_v1_status"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    name = Column(String(128), nullable=False, unique=True)
    status = Column(String(16), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class PrincipalV1(Base):
    """Persisted issuer/subject identity; it intentionally has no password."""

    __tablename__ = "principal_v1"
    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_principal_v1_issuer_subject"),
        CheckConstraint(
            "length(id) = 36 AND lower(id) = id "
            "AND substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' "
            "AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'",
            name="ck_principal_v1_id_canonical_uuid",
        ),
        CheckConstraint(
            "length(trim(issuer)) > 0 AND length(trim(subject)) > 0",
            name="ck_principal_v1_identity_nonempty",
        ),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_principal_v1_status"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    issuer = Column(String(255), nullable=False)
    subject = Column(String(255), nullable=False)
    status = Column(String(16), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class TenantMembershipV1(Base):
    """Active membership connecting one persisted principal to one tenant."""

    __tablename__ = "tenant_membership_v1"
    __table_args__ = (
        CheckConstraint("role IN ('viewer', 'trader', 'admin')", name="ck_tenant_membership_v1_role"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_tenant_membership_v1_status"),
    )

    tenant_id = Column(
        String(36),
        ForeignKey("tenant_v1.id", name="fk_tenant_membership_v1_tenant", ondelete="RESTRICT"),
        primary_key=True,
        nullable=False,
    )
    principal_id = Column(
        String(36),
        ForeignKey("principal_v1.id", name="fk_tenant_membership_v1_principal", ondelete="RESTRICT"),
        primary_key=True,
        nullable=False,
    )
    role = Column(String(16), nullable=False, default="viewer", server_default="viewer")
    status = Column(String(16), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class BrokerAccountV1(Base):
    """Opaque broker account reference owned by exactly one tenant.

    ``account_ref`` is an application-level opaque identifier only.  No API
    key, secret, token, passphrase, or other credential belongs in this table.
    """

    __tablename__ = "broker_account_v1"
    __table_args__ = (
        UniqueConstraint(
            "venue",
            "environment",
            "account_ref",
            name="uq_broker_account_v1_venue_environment_ref",
        ),
        CheckConstraint(
            "length(id) = 36 AND lower(id) = id "
            "AND substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' "
            "AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'",
            name="ck_broker_account_v1_id_canonical_uuid",
        ),
        CheckConstraint(
            "length(trim(venue)) > 0 AND length(trim(environment)) > 0 "
            "AND length(trim(account_ref)) > 0",
            name="ck_broker_account_v1_identity_nonempty",
        ),
        CheckConstraint(
            "environment IN ('paper', 'testnet', 'demo', 'live')",
            name="ck_broker_account_v1_environment",
        ),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_broker_account_v1_status"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    tenant_id = Column(
        String(36),
        ForeignKey("tenant_v1.id", name="fk_broker_account_v1_tenant", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    venue = Column(String(64), nullable=False)
    environment = Column(String(16), nullable=False)
    account_ref = Column(String(255), nullable=False)
    status = Column(String(16), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class CredentialCiphertextV1(Base):
    """Ciphertext de credencial de exchange (B3, envelope encryption via AWS KMS).

    Invariante de schema: a tabela **não** possui coluna de plaintext. O valor
    guardado é o blob devolvido pelo KMS, amarrado à credencial pelo
    `EncryptionContext` (`provider`/`credential`), o que impede reaproveitar um
    blob em outra credencial. A versão sobe a cada `put`/rotação e é usada pelo
    cache do cofre para invalidar entradas antigas.
    """

    __tablename__ = "credential_ciphertext_v1"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "credential",
            name="uq_credential_ciphertext_v1_identity",
        ),
        CheckConstraint("version >= 1", name="ck_credential_ciphertext_v1_version_positive"),
        CheckConstraint(
            "length(trim(provider)) > 0 AND length(trim(credential)) > 0",
            name="ck_credential_ciphertext_v1_identity_nonempty",
        ),
        CheckConstraint(
            "length(ciphertext) > 0", name="ck_credential_ciphertext_v1_ciphertext_nonempty"
        ),
    )

    id = Column(Integer, primary_key=True)
    provider = Column(String(64), nullable=False)
    credential = Column(String(128), nullable=False)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    ciphertext = Column(LargeBinary, nullable=False)
    kms_key_id = Column(String(256), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

# ---------------------------------------------------------------------------
# B4 — Multi-user identity, sessions and per-user exchange credentials.
#
# Invariantes de schema desta seção:
#   * Nenhuma tabela abaixo possui coluna de plaintext de senha ou segredo.
#     `password_hash` é um PHC string Argon2id; segredos de exchange/MFA vivem
#     apenas em colunas `ciphertext` (blobs do KMS).
#   * Identidades são UUID canônicos em texto para funcionar igual em SQLite e
#     PostgreSQL, seguindo a convenção de `tenant_v1`/`principal_v1`.
#   * Credenciais são propriedade de exatamente um usuário; a unicidade de
#     rótulo ativo é um índice parcial (um usuário não pode ter duas contas
#     ativas com o mesmo rótulo no mesmo exchange/ambiente).
# ---------------------------------------------------------------------------

_CANONICAL_UUID_CHECK = (
    "length(id) = 36 AND lower(id) = id "
    "AND substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' "
    "AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'"
)
_CREDENTIAL_UUID_CHECK = _CANONICAL_UUID_CHECK.replace("id", "credential_id")
_ACTIVE_CREDENTIAL_STATUSES = "status IN ('pending_validation', 'active', 'invalid')"


class AppUserV1(Base):
    """Usuário autenticável do produto (multi-user dentro de um tenant)."""

    __tablename__ = "app_user_v1"
    __table_args__ = (
        CheckConstraint(_CANONICAL_UUID_CHECK, name="ck_app_user_v1_id_canonical_uuid"),
        CheckConstraint(
            "username = lower(username) AND length(username) BETWEEN 3 AND 64",
            name="ck_app_user_v1_username_canonical",
        ),
        CheckConstraint(
            "role IN ('admin', 'trader', 'viewer')", name="ck_app_user_v1_role"
        ),
        CheckConstraint(
            "status IN ('active', 'disabled', 'pending')", name="ck_app_user_v1_status"
        ),
        CheckConstraint("token_version >= 1", name="ck_app_user_v1_token_version_positive"),
        CheckConstraint("failed_login_count >= 0", name="ck_app_user_v1_failed_login_nonnegative"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    username = Column(String(64), nullable=False, unique=True)
    email = Column(String(255), nullable=True, unique=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(16), nullable=False, default="trader", server_default="trader")
    status = Column(String(16), nullable=False, default="active", server_default="active")
    token_version = Column(Integer, nullable=False, default=1, server_default="1")
    failed_login_count = Column(Integer, nullable=False, default=0, server_default="0")
    locked_until = Column(DateTime, nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    password_changed_at = Column(DateTime, nullable=False, default=utc_now)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AuthSessionV1(Base):
    """Sessão server-side; o JWT de acesso só é aceito enquanto ela for ativa."""

    __tablename__ = "auth_session_v1"
    __table_args__ = (
        CheckConstraint(_CANONICAL_UUID_CHECK, name="ck_auth_session_v1_id_canonical_uuid"),
        CheckConstraint(
            "status IN ('active', 'revoked', 'expired')", name="ck_auth_session_v1_status"
        ),
        Index("ix_auth_session_v1_user_status", "user_id", "status"),
        Index("ix_auth_session_v1_expires_at", "expires_at"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_auth_session_v1_user", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status = Column(String(16), nullable=False, default="active", server_default="active")
    mfa_verified = Column(Boolean, nullable=False, default=False, server_default="false")
    csrf_token_hash = Column(String(64), nullable=False)
    ip_hash = Column(String(64), nullable=True)
    user_agent_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    last_used_at = Column(DateTime, nullable=False, default=utc_now)
    expires_at = Column(DateTime, nullable=False)
    absolute_expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    revoked_reason = Column(String(64), nullable=True)


class AuthRefreshTokenV1(Base):
    """Refresh opaco rotativo; só o SHA-256 é persistido (nunca o token)."""

    __tablename__ = "auth_refresh_token_v1"
    __table_args__ = (
        CheckConstraint(_CANONICAL_UUID_CHECK, name="ck_auth_refresh_token_v1_id_canonical_uuid"),
        CheckConstraint(
            "status IN ('active', 'used', 'revoked')", name="ck_auth_refresh_token_v1_status"
        ),
        Index("ix_auth_refresh_token_v1_session", "session_id", "status"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    session_id = Column(
        String(36),
        ForeignKey("auth_session_v1.id", name="fk_auth_refresh_token_v1_session", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = Column(String(64), nullable=False, unique=True)
    status = Column(String(16), nullable=False, default="active", server_default="active")
    issued_at = Column(DateTime, nullable=False, default=utc_now)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    replaced_by_hash = Column(String(64), nullable=True)


class AuthLoginAttemptV1(Base):
    """Tentativas de login para bloqueio progressivo; nunca guarda a senha."""

    __tablename__ = "auth_login_attempt_v1"
    __table_args__ = (
        CheckConstraint(
            "length(trim(username)) > 0", name="ck_auth_login_attempt_v1_username_nonempty"
        ),
        Index("ix_auth_login_attempt_v1_username_time", "username", "attempted_at"),
        Index("ix_auth_login_attempt_v1_ip_time", "ip_hash", "attempted_at"),
    )

    id = Column(Integer, primary_key=True)
    username = Column(String(64), nullable=False)
    ip_hash = Column(String(64), nullable=True)
    success = Column(Boolean, nullable=False, default=False)
    failure_code = Column(String(64), nullable=True)
    attempted_at = Column(DateTime, nullable=False, default=utc_now)


class AuthAuditEventV1(Base):
    """Trilha de auditoria de autenticação; `detail_json` não contém segredo."""

    __tablename__ = "auth_audit_event_v1"
    __table_args__ = (
        Index("ix_auth_audit_event_v1_type_time", "event_type", "created_at"),
        Index("ix_auth_audit_event_v1_user_time", "user_id", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    event_type = Column(String(64), nullable=False)
    user_id = Column(String(36), nullable=True)
    username = Column(String(64), nullable=True)
    success = Column(Boolean, nullable=False, default=False)
    ip_hash = Column(String(64), nullable=True)
    user_agent_hash = Column(String(64), nullable=True)
    correlation_id = Column(String(128), nullable=True)
    detail_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)


class PasswordResetV1(Base):
    """Token de redefinição de senha, somente hash, uso único e TTL curto."""

    __tablename__ = "password_reset_v1"
    __table_args__ = (
        CheckConstraint(_CANONICAL_UUID_CHECK, name="ck_password_reset_v1_id_canonical_uuid"),
        Index("ix_password_reset_v1_user", "user_id", "used_at"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_password_reset_v1_user", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    token_hash = Column(String(64), nullable=False, unique=True)
    requested_ip_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)


class UserMfaV1(Base):
    """Configuração MFA do usuário; o segredo TOTP fica em `user_secret_ciphertext_v1`."""

    __tablename__ = "user_mfa_v1"
    __table_args__ = (
        CheckConstraint("method IN ('totp')", name="ck_user_mfa_v1_method"),
        CheckConstraint(
            "status IN ('pending', 'active', 'disabled')", name="ck_user_mfa_v1_status"
        ),
    )

    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_user_mfa_v1_user", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    method = Column(String(16), nullable=False, default="totp", server_default="totp")
    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    confirmed_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)


class UserSecretCiphertextV1(Base):
    """Ciphertext de segredo do usuário (ex.: TOTP); sem coluna de plaintext."""

    __tablename__ = "user_secret_ciphertext_v1"
    __table_args__ = (
        UniqueConstraint("user_id", "secret_type", name="uq_user_secret_ciphertext_v1_identity"),
        CheckConstraint(
            "secret_type IN ('mfa_totp')", name="ck_user_secret_ciphertext_v1_type"
        ),
        CheckConstraint("version >= 1", name="ck_user_secret_ciphertext_v1_version_positive"),
        CheckConstraint(
            "length(ciphertext) > 0", name="ck_user_secret_ciphertext_v1_ciphertext_nonempty"
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_user_secret_ciphertext_v1_user", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    secret_type = Column(String(32), nullable=False)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    ciphertext = Column(LargeBinary, nullable=False)
    kms_key_id = Column(String(256), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ExchangeCredentialV1(Base):
    """Metadados de uma credencial de exchange pertencente a um único usuário.

    O valor da API key/secret **não** está aqui: `encrypted_key_reference` e
    `encrypted_secret_reference` são referências opacas à linha de ciphertext.
    """

    __tablename__ = "exchange_credential_v1"
    __table_args__ = (
        CheckConstraint(_CREDENTIAL_UUID_CHECK, name="ck_exchange_credential_v1_id_canonical_uuid"),
        CheckConstraint(
            "environment IN ('testnet', 'demo', 'live')",
            name="ck_exchange_credential_v1_environment",
        ),
        CheckConstraint(
            "status IN ('pending_validation', 'active', 'invalid', 'revoked')",
            name="ck_exchange_credential_v1_status",
        ),
        CheckConstraint(
            "validation_status IN ('unverified', 'passed', 'failed', 'permissions_unverified')",
            name="ck_exchange_credential_v1_validation_status",
        ),
        CheckConstraint("version >= 1", name="ck_exchange_credential_v1_version_positive"),
        CheckConstraint("key_version >= 0 AND secret_version >= 0",
                        name="ck_exchange_credential_v1_secret_versions"),
        CheckConstraint(
            "length(trim(exchange)) > 0 AND length(trim(account_label)) > 0",
            name="ck_exchange_credential_v1_identity_nonempty",
        ),
        Index("ix_exchange_credential_v1_user_status", "user_id", "status"),
        Index(
            "uq_exchange_credential_v1_active_label",
            "user_id",
            "exchange",
            "environment",
            "account_label",
            unique=True,
            postgresql_where=_text(_ACTIVE_CREDENTIAL_STATUSES),
            sqlite_where=_text(_ACTIVE_CREDENTIAL_STATUSES),
        ),
    )

    credential_id = Column(
        String(36), primary_key=True, nullable=False, default=lambda: str(uuid4())
    )
    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_exchange_credential_v1_user", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    exchange = Column(String(32), nullable=False)
    environment = Column(String(16), nullable=False)
    account_label = Column(String(64), nullable=False)
    status = Column(
        String(24), nullable=False, default="pending_validation", server_default="pending_validation"
    )
    encrypted_key_reference = Column(String(128), nullable=True)
    encrypted_secret_reference = Column(String(128), nullable=True)
    key_version = Column(Integer, nullable=False, default=0, server_default="0")
    secret_version = Column(Integer, nullable=False, default=0, server_default="0")
    version = Column(Integer, nullable=False, default=1, server_default="1")
    validation_status = Column(
        String(32), nullable=False, default="unverified", server_default="unverified"
    )
    permissions_json = Column(JSON, nullable=False, default=dict)
    account_identity = Column(String(128), nullable=True)
    validated_at = Column(DateTime, nullable=True)
    last_error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    revoked_at = Column(DateTime, nullable=True)


class ExchangeCredentialCiphertextV1(Base):
    """Ciphertext por campo (key/secret) amarrado ao contexto completo do KMS."""

    __tablename__ = "exchange_credential_ciphertext_v1"
    __table_args__ = (
        UniqueConstraint(
            "credential_id", "secret_type", name="uq_exchange_credential_ciphertext_v1_field"
        ),
        CheckConstraint(
            "secret_type IN ('api_key', 'api_secret')",
            name="ck_exchange_credential_ciphertext_v1_type",
        ),
        CheckConstraint("version >= 1", name="ck_exchange_credential_ciphertext_v1_version"),
        CheckConstraint(
            "length(ciphertext) > 0", name="ck_exchange_credential_ciphertext_v1_nonempty"
        ),
        CheckConstraint(
            "environment IN ('testnet', 'demo', 'live')",
            name="ck_exchange_credential_ciphertext_v1_environment",
        ),
        Index("ix_exchange_credential_ciphertext_v1_user", "user_id", "credential_id"),
    )

    id = Column(Integer, primary_key=True)
    credential_id = Column(
        String(36),
        ForeignKey(
            "exchange_credential_v1.credential_id",
            name="fk_exchange_credential_ciphertext_v1_credential",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    user_id = Column(String(36), nullable=False)
    exchange = Column(String(32), nullable=False)
    environment = Column(String(16), nullable=False)
    secret_type = Column(String(16), nullable=False)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    ciphertext = Column(LargeBinary, nullable=False)
    kms_key_id = Column(String(256), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class LiveAuthorizationV1(Base):
    """Autorização explícita de live por usuário; só admin aprova."""

    __tablename__ = "live_authorization_v1"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'revoked', 'expired')",
            name="ck_live_authorization_v1_status",
        ),
        Index("uq_live_authorization_v1_user", "user_id", unique=True),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_live_authorization_v1_user", ondelete="RESTRICT"),
        nullable=False,
    )
    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    reason = Column(String(255), nullable=True)
    requested_at = Column(DateTime, nullable=False, default=utc_now)
    approved_by = Column(String(36), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)


class LiveExecutionArmV1(Base):
    """Armadura durável de execução live por usuário (B4-LIVE).

    Sem uma linha válida (não revogada, não expirada, credential correspondente),
    a fábrica de conectores recusa construir o adapter mainnet. O padrão é
    desarmado; reinício não rearma nada.
    """

    __tablename__ = "live_execution_arm_v1"
    __table_args__ = (
        CheckConstraint(
            "environment = 'live'", name="ck_live_execution_arm_v1_environment"
        ),
        Index("ix_live_execution_arm_v1_expires_at", "expires_at"),
    )

    user_id = Column(
        String(36),
        ForeignKey("app_user_v1.id", name="fk_live_execution_arm_v1_user", ondelete="RESTRICT"),
        primary_key=True,
        nullable=False,
    )
    credential_id = Column(
        String(36),
        ForeignKey(
            "exchange_credential_v1.credential_id",
            name="fk_live_execution_arm_v1_credential",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    environment = Column(String(16), nullable=False, default="live", server_default="live")
    armed_at = Column(DateTime, nullable=False, default=utc_now)
    expires_at = Column(DateTime, nullable=False)
    armed_by = Column(String(36), nullable=False)
    reason = Column(String(255), nullable=True)
    revoked_at = Column(DateTime, nullable=True)


class ExecutionControlV1(Base):
    """Desligamento emergencial de execução (global ou por usuário)."""

    __tablename__ = "execution_control_v1"
    __table_args__ = (
        CheckConstraint(
            "scope_key = 'global' OR scope_key LIKE 'user:%'",
            name="ck_execution_control_v1_scope",
        ),
    )

    scope_key = Column(String(64), primary_key=True, nullable=False)
    user_id = Column(String(36), nullable=True)
    emergency_disabled = Column(Boolean, nullable=False, default=False, server_default="false")
    reason = Column(String(255), nullable=True)
    updated_by = Column(String(36), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class PositionLedgerV1(Base):
    """Fonte única de verdade para posições abertas e realizadas (B5).

    ``quantity`` é o saldo remanescente; ``average_entry_price`` incorpora
    apenas entradas, e ``fees_paid`` acumula taxas de entrada e saída. O status
    é ``open`` ou ``closed``; nunca há mais de uma linha aberta por
    (account_id, symbol) no fluxo spot.
    """

    __tablename__ = "position_ledger_v1"
    __table_args__ = (
        Index("ix_position_ledger_v1_account_symbol_status", "account_id", "symbol", "status"),
        Index("ix_position_ledger_v1_status_updated", "status", "updated_at"),
        CheckConstraint("quantity >= 0", name="ck_position_ledger_v1_quantity"),
        CheckConstraint("fees_paid >= 0", name="ck_position_ledger_v1_fees"),
    )

    id = Column(Integer, primary_key=True)
    account_id = Column(String(64), nullable=False)
    symbol = Column(String(64), nullable=False)
    action = Column(String(8), nullable=False)
    quantity = Column(Float, nullable=False, default=0.0)
    average_entry_price = Column(Float, nullable=False, default=0.0)
    fees_paid = Column(Float, nullable=False, default=0.0)
    entry_fees_paid = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    stop_loss = Column(Float, nullable=True)
    take_profit = Column(Float, nullable=True)
    breakeven_trigger = Column(Float, nullable=True)
    status = Column(String(16), nullable=False, default="open")
    last_order_id = Column(String(128), nullable=True)
    opened_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    closed_at = Column(DateTime, nullable=True)


class PositionFillV1(Base):
    """Registro imutável de cada fill aplicado ao ledger.

    ``fill_key`` é o idempotency key derivado de ordem/quantidade/preço/ação;
    repetir a mesma execução não altera o ledger.
    """

    __tablename__ = "position_fill_v1"
    __table_args__ = (
        UniqueConstraint("fill_key", name="uq_position_fill_v1_fill_key"),
        Index("ix_position_fill_v1_account_symbol_time", "account_id", "symbol", "filled_at"),
    )

    id = Column(Integer, primary_key=True)
    fill_key = Column(String(160), nullable=False)
    position_id = Column(Integer, ForeignKey("position_ledger_v1.id", ondelete="CASCADE"), nullable=False)
    account_id = Column(String(64), nullable=False)
    symbol = Column(String(64), nullable=False)
    action = Column(String(8), nullable=False)
    quantity = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    fee = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    order_id = Column(String(128), nullable=True)
    client_order_id = Column(String(128), nullable=True)
    source = Column(String(32), nullable=False, default="exchange")
    filled_at = Column(DateTime, nullable=False, default=utc_now)


class CredentialVaultV1(Base):
    """One encrypted credential envelope per broker account; never plaintext."""

    __tablename__ = "credential_vault_v1"
    __table_args__ = (
        CheckConstraint(
            _canonical_uuid_check(),
            name="ck_credential_vault_v1_id_canonical_uuid",
        ),
        UniqueConstraint("broker_account_id", name="uq_credential_vault_v1_account"),
        CheckConstraint("version >= 1", name="ck_credential_vault_v1_version_positive"),
        CheckConstraint("status IN ('active', 'revoked')", name="ck_credential_vault_v1_status"),
        CheckConstraint(
            "(status = 'active' AND encrypted_data_key IS NOT NULL "
            "AND length(encrypted_data_key) > 0 AND nonce IS NOT NULL AND length(nonce) = 12 "
            "AND ciphertext IS NOT NULL AND length(ciphertext) >= 16) "
            "OR (status = 'revoked' AND encrypted_data_key IS NULL "
            "AND nonce IS NULL AND ciphertext IS NULL)",
            name="ck_credential_vault_v1_envelope_state",
        ),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    broker_account_id = Column(
        String(36),
        ForeignKey("broker_account_v1.id", name="fk_credential_vault_v1_account", ondelete="RESTRICT"),
        nullable=False,
    )
    version = Column(Integer, nullable=False, default=1, server_default="1")
    status = Column(String(16), nullable=False, default="active", server_default="active")
    kms_key_arn = Column(String(512), nullable=False)
    encrypted_data_key = Column(LargeBinary, nullable=True)
    nonce = Column(LargeBinary, nullable=True)
    ciphertext = Column(LargeBinary, nullable=True)
    updated_by_principal_id = Column(
        String(36),
        ForeignKey("principal_v1.id", name="fk_credential_vault_v1_updated_by", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    def __repr__(self) -> str:
        return "<CredentialVaultV1 redacted>"


class CredentialVaultAuditV1(Base):
    """Metadata-only audit records for credential lifecycle and access."""

    __tablename__ = "credential_vault_audit_v1"
    __table_args__ = (
        CheckConstraint(
            _canonical_uuid_check(),
            name="ck_credential_vault_audit_v1_id_canonical_uuid",
        ),
        CheckConstraint(
            "event_type IN ('created', 'rotated', 'accessed', 'revoked')",
            name="ck_credential_vault_audit_v1_event_type",
        ),
        CheckConstraint(
            "credential_version >= 1",
            name="ck_credential_vault_audit_v1_version_positive",
        ),
        Index(
            "ix_credential_vault_audit_v1_account_time",
            "broker_account_id",
            "occurred_at",
        ),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    broker_account_id = Column(
        String(36),
        ForeignKey("broker_account_v1.id", name="fk_credential_vault_audit_v1_account", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_principal_id = Column(
        String(36),
        ForeignKey("principal_v1.id", name="fk_credential_vault_audit_v1_actor", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type = Column(String(16), nullable=False)
    credential_version = Column(Integer, nullable=False)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    def __repr__(self) -> str:
        return "<CredentialVaultAuditV1 metadata-only>"


class LedgerScopeV1(Base):
    """Escopo financeiro separado por conta persistida; não atesta autenticidade."""

    __tablename__ = "ledger_scope_v1"
    __table_args__ = (
        UniqueConstraint("broker_account_id", name="uq_ledger_scope_v1_broker_account"),
        CheckConstraint(
            "length(id) = 36 AND lower(id) = id AND substr(id, 9, 1) = '-' "
            "AND substr(id, 14, 1) = '-' AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'",
            name="ck_ledger_scope_v1_id_uuid",
        ),
        CheckConstraint("length(trim(base_asset)) > 0", name="ck_ledger_scope_v1_base_asset"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    broker_account_id = Column(
        String(36),
        ForeignKey("broker_account_v1.id", name="fk_ledger_scope_v1_broker_account", ondelete="RESTRICT"),
        nullable=False,
    )
    base_asset = Column(String(32), nullable=False)
    created_at_utc = Column(DateTime(timezone=True), nullable=False)


class LedgerCoverageManifestV1(Base):
    """Manifesto append-only de cobertura; complete não é autoautorização."""

    __tablename__ = "ledger_coverage_manifest_v1"
    __table_args__ = (
        UniqueConstraint("scope_id", "manifest_id", name="uq_ledger_coverage_manifest_scope_id"),
        CheckConstraint("length(trim(endpoint)) > 0", name="ck_ledger_coverage_endpoint"),
        CheckConstraint(
            "reconciliation_status IN ('pending', 'attention')",
            name="ck_ledger_coverage_reconciliation_status",
        ),
        CheckConstraint(
            "coverage_start_utc < coverage_end_utc",
            name="ck_ledger_coverage_interval",
        ),
        CheckConstraint(
            "complete = false",
            name="ck_ledger_coverage_not_verified_in_foundation",
        ),
    )

    manifest_id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    scope_id = Column(
        String(36),
        ForeignKey("ledger_scope_v1.id", name="fk_ledger_coverage_scope", ondelete="RESTRICT"),
        nullable=False,
    )
    endpoint = Column(String(128), nullable=False)
    requested_at_utc = Column(DateTime(timezone=True), nullable=False)
    received_at_utc = Column(DateTime(timezone=True), nullable=False)
    cursor_start = Column(String(255))
    cursor_end = Column(String(255))
    coverage_start_utc = Column(DateTime(timezone=True), nullable=False)
    coverage_end_utc = Column(DateTime(timezone=True), nullable=False)
    expected_assets_json = Column(JSON, nullable=False)
    complete = Column(Boolean, nullable=False, default=False, server_default="false")
    reconciliation_status = Column(String(16), nullable=False, default="pending", server_default="pending")


class LedgerBalanceSnapshotV1(Base):
    """Saldo observado por ativo, ligado a um manifesto de cobertura persistido."""

    __tablename__ = "ledger_balance_snapshot_v1"
    __table_args__ = (
        UniqueConstraint(
            "scope_id", "snapshot_id", "asset", name="uq_ledger_balance_scope_snapshot_asset"
        ),
        ForeignKeyConstraint(
            ["scope_id", "coverage_manifest_id"],
            ["ledger_coverage_manifest_v1.scope_id", "ledger_coverage_manifest_v1.manifest_id"],
            name="fk_ledger_balance_coverage_manifest",
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(trim(asset)) > 0", name="ck_ledger_balance_asset"),
        CheckConstraint(
            "free_amount >= 0 AND locked_amount >= 0 AND total_amount >= 0",
            name="ck_ledger_balance_nonnegative",
        ),
        CheckConstraint("length(trim(source_cursor)) > 0", name="ck_ledger_balance_cursor"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    scope_id = Column(String(36), nullable=False)
    snapshot_id = Column(String(36), nullable=False)
    asset = Column(String(32), nullable=False)
    free_amount = Column(Numeric(38, 18), nullable=False)
    locked_amount = Column(Numeric(38, 18), nullable=False)
    total_amount = Column(Numeric(38, 18), nullable=False)
    as_of_utc = Column(DateTime(timezone=True), nullable=False)
    ingested_at_utc = Column(DateTime(timezone=True), nullable=False)
    source_cursor = Column(String(255), nullable=False)
    coverage_manifest_id = Column(String(36), nullable=False)


class LedgerFactV1(Base):
    """Fato financeiro append-only; preenchimento não significa verificação."""

    __tablename__ = "ledger_fact_v1"
    __table_args__ = (
        UniqueConstraint(
            "scope_id", "fact_type", "source_event_id", "source_line_no",
            name="uq_ledger_fact_scope_event_line",
        ),
        CheckConstraint(
            "fact_type IN ('fill', 'fee', 'funding', 'cashflow')",
            name="ck_ledger_fact_type",
        ),
        CheckConstraint(
            "length(trim(source_event_id)) > 0 AND length(trim(asset)) > 0 "
            "AND length(trim(adapter_name)) > 0 AND length(trim(adapter_version)) > 0",
            name="ck_ledger_fact_identity_nonempty",
        ),
        CheckConstraint("source_line_no >= 0", name="ck_ledger_fact_line_no"),
        CheckConstraint("amount <> 0", name="ck_ledger_fact_nonzero_amount"),
        CheckConstraint(
            "(fact_type = 'fill' AND venue_order_id IS NOT NULL AND length(trim(venue_order_id)) > 0 "
            "AND venue_trade_id IS NOT NULL AND length(trim(venue_trade_id)) > 0 "
            "AND symbol IS NOT NULL AND length(trim(symbol)) > 0 AND side IS NOT NULL "
            "AND side IN ('buy', 'sell') AND quantity IS NOT NULL AND quantity > 0 "
            "AND price IS NOT NULL AND price > 0) OR "
            "(fact_type = 'fee' AND fee_asset IS NOT NULL AND length(trim(fee_asset)) > 0 "
            "AND fee_amount IS NOT NULL AND fee_amount <> 0) OR "
            "(fact_type = 'funding' AND funding_period_start_utc IS NOT NULL "
            "AND funding_period_end_utc IS NOT NULL AND funding_period_start_utc < funding_period_end_utc) OR "
            "(fact_type = 'cashflow' AND cashflow_kind IS NOT NULL "
            "AND cashflow_kind IN ('deposit', 'withdrawal', 'transfer') "
            "AND external_reference IS NOT NULL AND length(trim(external_reference)) > 0)",
            name="ck_ledger_fact_type_required_fields",
        ),
        CheckConstraint(
            "raw_evidence_sha256 IS NULL OR length(raw_evidence_sha256) = 64",
            name="ck_ledger_fact_raw_digest_length",
        ),
        Index("ix_ledger_fact_scope_occurred", "scope_id", "occurred_at_utc", "id"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    scope_id = Column(
        String(36),
        ForeignKey("ledger_scope_v1.id", name="fk_ledger_fact_scope", ondelete="RESTRICT"),
        nullable=False,
    )
    fact_type = Column(String(16), nullable=False)
    source_event_id = Column(String(255), nullable=False)
    source_line_no = Column(Integer, nullable=False, default=0, server_default="0")
    source_sequence = Column(BigInteger)
    asset = Column(String(32), nullable=False)
    amount = Column(Numeric(38, 18), nullable=False)
    occurred_at_utc = Column(DateTime(timezone=True), nullable=False)
    ingested_at_utc = Column(DateTime(timezone=True), nullable=False)
    client_order_id = Column(String(160))
    venue_order_id = Column(String(160))
    venue_trade_id = Column(String(160))
    symbol = Column(String(64))
    side = Column(String(8))
    quantity = Column(Numeric(38, 18))
    price = Column(Numeric(38, 18))
    fee_asset = Column(String(32))
    fee_amount = Column(Numeric(38, 18))
    funding_period_start_utc = Column(DateTime(timezone=True))
    funding_period_end_utc = Column(DateTime(timezone=True))
    funding_rate = Column(Numeric(38, 18))
    cashflow_kind = Column(String(16))
    external_reference = Column(String(255))
    adapter_name = Column(String(64), nullable=False)
    adapter_version = Column(String(64), nullable=False)
    raw_evidence_ref = Column(String(512))
    raw_evidence_sha256 = Column(String(64))


class LedgerPeriodClosureV1(Base):
    """Tentativa imutável de fechamento; somente reconciliador futuro poderá produzi-la."""

    __tablename__ = "ledger_period_closure_v1"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scope_id", "opening_manifest_id"],
            ["ledger_coverage_manifest_v1.scope_id", "ledger_coverage_manifest_v1.manifest_id"],
            name="fk_ledger_closure_opening_manifest",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["scope_id", "closing_manifest_id"],
            ["ledger_coverage_manifest_v1.scope_id", "ledger_coverage_manifest_v1.manifest_id"],
            name="fk_ledger_closure_closing_manifest",
            ondelete="RESTRICT",
        ),
        CheckConstraint("period_start_utc < period_end_utc", name="ck_ledger_closure_period"),
        CheckConstraint("fact_count >= 0 AND missing_count >= 0 AND late_count >= 0", name="ck_ledger_closure_counts"),
        CheckConstraint(
            "status IN ('open', 'attention')",
            name="ck_ledger_closure_not_verified_in_foundation",
        ),
        CheckConstraint(
            "closed_at_utc IS NULL",
            name="ck_ledger_closure_no_verified_timestamp_in_foundation",
        ),
        Index("ix_ledger_closure_scope_period", "scope_id", "period_start_utc", "period_end_utc"),
    )

    id = Column(String(36), primary_key=True, nullable=False, default=lambda: str(uuid4()))
    scope_id = Column(String(36), nullable=False)
    period_start_utc = Column(DateTime(timezone=True), nullable=False)
    period_end_utc = Column(DateTime(timezone=True), nullable=False)
    opening_manifest_id = Column(String(36), nullable=False)
    closing_manifest_id = Column(String(36), nullable=False)
    fact_watermark_utc = Column(DateTime(timezone=True), nullable=False)
    fact_count = Column(Integer, nullable=False)
    missing_count = Column(Integer, nullable=False)
    late_count = Column(Integer, nullable=False)
    fees_included = Column(Boolean, nullable=False)
    funding_included = Column(Boolean, nullable=False)
    cashflows_reconciled = Column(Boolean, nullable=False)
    balances_reconciled = Column(Boolean, nullable=False)
    status = Column(String(16), nullable=False)
    recorded_at_utc = Column(DateTime(timezone=True), nullable=False)
    closed_at_utc = Column(DateTime(timezone=True))

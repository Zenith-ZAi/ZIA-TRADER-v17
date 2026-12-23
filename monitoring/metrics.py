from prometheus_client import Gauge, Counter, Histogram

# Métricas de Trading
TRADING_PNL = Gauge("zia_trader_pnl_total", "Total PnL do ZIA Trader")
TRADING_BALANCE = Gauge("zia_trader_account_balance", "Saldo atual da conta do ZIA Trader")
TRADING_OPEN_POSITIONS = Gauge("zia_trader_open_positions", "Número de posições abertas")
TRADING_ORDER_COUNT = Counter("zia_trader_order_count", "Contador de ordens executadas")
TRADING_EXECUTION_LATENCY = Gauge("zia_trader_execution_latency_seconds", "Latência de execução de ordens em segundos")

# Métricas de IA
AI_PREDICTION_CONFIDENCE = Gauge("zia_trader_ai_prediction_confidence", "Confiança da última previsão da IA")
AI_LOCAL_DECISION_LATENCY = Histogram("zia_trader_ai_local_decision_latency_seconds", "Latência local da decisão, sem rede da exchange", buckets=(0.001, 0.003, 0.005, 0.010, 0.020, 0.050, 0.100, 0.250, 1.0))
AI_NEWS_FETCH_LATENCY = Histogram("zia_trader_ai_news_fetch_latency_seconds", "Latência de consulta e normalização de notícias", buckets=(0.010, 0.050, 0.100, 0.250, 0.500, 1.0, 3.0, 10.0))

# Métricas do Sistema
SYSTEM_ERROR_COUNT = Counter("zia_trader_system_error_count", "Contador de erros do sistema")
SYSTEM_LOG_COUNT = Counter("zia_trader_system_log_count", "Contador de logs do sistema por nível", ["level"])
RECONCILIATION_DIVERGENCE = Counter("reconciliation_divergence_total", "Divergências detectadas pela reconciliação")
KILL_SWITCH_ACTIVE = Gauge("zia_kill_switch_active", "Estado do kill switch: 1 ativo, 0 inativo")
DAILY_DRAWDOWN_RATIO = Gauge("zia_daily_drawdown_ratio", "Drawdown diário relativo")
PROVIDER_REQUESTS = Counter("zia_provider_requests_total", "Chamadas a provedores por resultado", ["provider", "status"])

# B18: only bounded labels, normalized route templates and reason enums.
API_HTTP_REQUESTS = Counter("zia_b18_http_requests_total", "Requests API por rota/status", ["method", "route", "status"])
API_HTTP_LATENCY = Histogram("zia_b18_http_request_duration_seconds", "Duração das requests", ["method", "route"], buckets=(0.005, 0.025, 0.1, 0.5, 1.0, 5.0, 15.0))
EXCHANGE_CONNECTED = Gauge("zia_b18_exchange_connected", "Conexão de mercado: 1 conectado, 0 desconectado")
MARKET_DATA_AGE_SECONDS = Gauge("zia_b18_market_data_age_seconds", "Idade da última observação de mercado (-1 sem evidência)")
MODEL_INFERENCE_LATENCY = Histogram("zia_b18_model_inference_latency_seconds", "Latência observada de inferência local", buckets=(0.001, 0.005, 0.02, 0.1, 0.5, 2.0))
WORKER_HEARTBEAT_TIMESTAMP = Gauge("zia_b18_worker_heartbeat_unixtime", "Último heartbeat do worker")
WORKER_HEALTHY = Gauge("zia_b18_worker_healthy", "Worker idle/health checks passaram")
WORKER_RESTARTS = Counter("zia_b18_worker_restarts_total", "Reinícios observados do processo worker")

# B18: ciclo de vida de ordens e rejeições de Gates (labels de cardinalidade limitada).
ORDER_LIFECYCLE = Counter(
    "zia_b18_order_lifecycle_total",
    "Resultados de OrderManager por ação/status/código de motivo (sem texto livre)",
    ["action", "status", "reason"],
)
RISK_GATE_REJECTIONS = Counter(
    "zia_b18_risk_gate_rejections_total",
    "Rejeições por categoria de Gate de risco/execução",
    ["gate"],
)


def classify_rejection_reason(reason: object) -> str:
    """Map free-text reasons to a bounded label set (never logs user/credential text)."""
    text = str(reason or "").lower()
    for code, markers in (
        ("unauthorized", ("autoriza", "permission", "permiss")),
        ("stale", ("stale", "desatualiz", "idade")),
        ("unavailable", ("indispon", "unavailable", "timeout", "conex")),
        ("missing_credentials", ("credenc", "credential", "api key", "api_key")),
        ("invalid", ("inválid", "invalid", "normaliz")),
        ("duplicate", ("duplic", "duplicate")),
        ("circuit_breaker", ("circuit", "drawdown", "kill")),
    ):
        if any(marker in text for marker in markers):
            return code
    return "other" if text else "none"


def record_order_lifecycle(action: str, result: object) -> None:
    """Record an OrderManager outcome; never raises into trading logic."""
    if not isinstance(result, dict):
        return
    status = str(result.get("status", "unknown"))[:32]
    reason = classify_rejection_reason(result.get("reason")) if status in {"rejected", "error", "failed"} else "none"
    ORDER_LIFECYCLE.labels(action=action, status=status, reason=reason).inc()
    if status in {"rejected", "error", "failed"}:
        RISK_GATE_REJECTIONS.labels(gate=reason).inc()

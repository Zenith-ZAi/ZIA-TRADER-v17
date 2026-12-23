"use strict";
// Pure presentation contract. It never infers a trading decision or changes gates.
(function (root) {
  function validNumber(value) { return typeof value === "number" && Number.isFinite(value); }
  function validateStatus(data) {
    if (!data || data.authoritative !== true || data.account_scope?.mode !== "single") {
      throw new Error("Backend autoritativo ainda não disponível.");
    }
    const gate = data.gate_status;
    if (!gate || gate.authoritative_backend !== true || !Array.isArray(gate.gates)) {
      throw new Error("Estado de Gates inválido.");
    }
    const ids = gate.gates.map((item) => item.gate_id);
    if (ids.length !== 12 || new Set(ids).size !== 12 || ids.some((id, index) => id !== `G${index + 1}`)) {
      throw new Error("Contrato G1–G12 inválido.");
    }
    if (gate.gates.some((item) => typeof item.reason !== "string" || ![true, false, null].includes(item.passed))) {
      throw new Error("Resultado de Gate inválido.");
    }
    return {
      ...data,
      balance: validNumber(data.balance) ? data.balance : null,
      daily_pnl: validNumber(data.daily_pnl) ? data.daily_pnl : null,
      open_positions: Array.isArray(data.open_positions) ? data.open_positions.filter((item) => typeof item.symbol === "string" && validNumber(item.quantity) && validNumber(item.entry_price) && validNumber(item.current_price)) : [],
      models: Array.isArray(data.models) ? data.models : null,
    };
  }
  function reconnectDelay(attempt, random = Math.random) {
    const bounded = Math.min(5, Math.max(0, Number(attempt) || 0));
    return Math.min(30000, 500 * (2 ** bounded)) + Math.floor(random() * 500);
  }
  function publicPayload(value) {
    if (!value || typeof value !== "object") return value;
    const clean = { ...value };
    delete clean.confirmation_token;
    delete clean.access_token;
    delete clean.refresh_token;
    if (clean.order && typeof clean.order === "object") clean.order = publicPayload(clean.order);
    if (clean.execution && typeof clean.execution === "object") clean.execution = publicPayload(clean.execution);
    return clean;
  }
  const TIMEFRAMES = Object.freeze({ "1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400 });
  const SOURCES = Object.freeze(["binance_public", "alpha_vantage", "yahoo_finance_api"]);
  function datasetKey(dataset) { return JSON.stringify([dataset.symbol, dataset.timeframe, dataset.source]); }
  function analysisEnabled(visibleRows, busy = false) { return !busy && integer(visibleRows) && visibleRows >= 35 && visibleRows <= 500; }
  function integer(value) { return typeof value === "number" && Number.isSafeInteger(value); }
  function utcMilliseconds(value) {
    if (typeof value !== "string" || value.length > 40 || !/(Z|[+-]00:00)$/.test(value)) return null;
    const ms = Date.parse(value.replace(/(\.\d{3})\d+(?=(?:Z|[+-]00:00)$)/, "$1"));
    return Number.isFinite(ms) ? ms : null;
  }
  function validProvenance(value) {
    if (value === null || value === undefined) return null;
    if (typeof value !== "object" || typeof value.provider !== "string" || typeof value.provider_symbol !== "string" || !/^[a-f0-9]{64}$/.test(value.dataset_sha256 || "")) return null;
    return { provider: value.provider, provider_symbol: value.provider_symbol, dataset_sha256: value.dataset_sha256,
      price_unit: typeof value.price_unit === "string" ? value.price_unit : "não informada",
      quote_status: typeof value.quote_status === "string" ? value.quote_status : "claim não verificada",
      volume_unit: typeof value.volume_unit === "string" ? value.volume_unit : "não normalizada",
      certification: typeof value.certification === "string" ? value.certification : "somente proveniência histórica",
      verification: typeof value.verification === "string" ? value.verification : "verificada na ingestão; não revalidada na leitura" };
  }
  function validateCatalog(data) {
    if (!data || data.schema_version !== "b16_candle_catalog_v1" || data.authoritative_backend !== true || data.execution_authorized !== false || data.production_eligible !== false || !Array.isArray(data.datasets) || !integer(data.total_datasets) || data.total_datasets < data.datasets.length) {
      throw new Error("Catálogo histórico inválido.");
    }
    return { ...data, datasets: data.datasets.map((item) => {
      if (!item || typeof item.symbol !== "string" || !item.symbol || !(item.timeframe in TIMEFRAMES) || !SOURCES.includes(item.source) || !integer(item.closed_rows_total) || item.closed_rows_total < 0 || !integer(item.observed_rows) || item.observed_rows < 0 || !integer(item.missing_intervals_estimate) || item.missing_intervals_estimate < 0 || !["complete_for_observed_bounds", "missing_intervals_detected", "unsupported_timeframe"].includes(item.coverage_status)) {
        throw new Error("Dataset do catálogo inválido.");
      }
      if (item.closed_rows_total > 0 && utcMilliseconds(item.latest_closed_close_at) === null) throw new Error("Frescor histórico inválido.");
      return { ...item, dataset_provenance: validProvenance(item.dataset_provenance) };
    }) };
  }
  function validateHistory(data, expected = {}) {
    if (!data || data.schema_version !== "b16_persisted_candles_v1" || data.authoritative_backend !== true || data.execution_authorized !== false || data.production_eligible !== false || data.orders_sent !== 0 || data.only_closed_candles !== true || !Array.isArray(data.items) || data.items.length > 500 || !(data.timeframe in TIMEFRAMES) || !SOURCES.includes(data.source)) {
      throw new Error("Contrato de candles persistidos inválido.");
    }
    for (const key of ["symbol", "timeframe", "source"]) {
      if (expected[key] !== undefined && expected[key] !== data[key]) throw new Error("Resposta fora do dataset selecionado.");
    }
    const asOf = utcMilliseconds(data.as_of);
    if (asOf === null || data.closed_rows_total !== undefined && (!integer(data.closed_rows_total) || data.closed_rows_total < 0) || typeof data.has_more_older !== "boolean") throw new Error("Janela histórica inválida.");
    let previous = -Infinity;
    const bars = data.items.map((item) => {
      const stamp = utcMilliseconds(item.timestamp);
      const closed = utcMilliseconds(item.closed_at);
      if (stamp === null || closed === null || closed !== stamp + TIMEFRAMES[data.timeframe] * 1000 || closed > asOf || stamp <= previous || !["open", "high", "low", "close", "volume"].every((key) => validNumber(item[key]))) {
        throw new Error("Vela aberta, duplicada, futura ou com horário inválido.");
      }
      if (item.open <= 0 || item.high <= 0 || item.low <= 0 || item.close <= 0 || item.volume < 0 || item.low > Math.min(item.open, item.close) || item.high < Math.max(item.open, item.close) || item.high < item.low) {
        throw new Error("OHLC/volume inválido.");
      }
      previous = stamp;
      return { timestamp: item.timestamp, closed_at: item.closed_at, open: item.open, high: item.high, low: item.low, close: item.close, volume: item.volume, volume_status: item.volume_status };
    });
    return { ...data, bars, dataset_provenance: validProvenance(data.dataset_provenance) };
  }
  function candleChart(data, size = {}) {
    const history = data && data.bars && data.schema_version === "b16_persisted_candles_v1" ? data : validateHistory(data);
    const width = validNumber(size.width) && size.width >= 200 ? size.width : 900;
    const height = validNumber(size.height) && size.height >= 160 ? size.height : 300;
    const left = 62, right = 16, top = 18, bottom = 32;
    const innerWidth = width - left - right, innerHeight = height - top - bottom;
    if (!history.bars.length) return { empty: true, width, height, points: [], priceTicks: [], timeTicks: [], step: 0 };
    const prices = history.bars.flatMap((bar) => [bar.high, bar.low]);
    const minimum = Math.min(...prices), maximum = Math.max(...prices);
    const padding = (maximum - minimum) * 0.06 || Math.max(Math.abs(maximum) * 0.001, 1e-6);
    const low = minimum - padding, high = maximum + padding;
    const step = innerWidth / history.bars.length;
    const x = (index) => left + (index + 0.5) * step;
    const y = (price) => top + (high - price) / (high - low) * innerHeight;
    const points = history.bars.map((bar, index) => ({
      x: x(index), highY: y(bar.high), lowY: y(bar.low), bodyY: Math.min(y(bar.open), y(bar.close)),
      bodyHeight: Math.max(1, Math.abs(y(bar.open) - y(bar.close))), bullish: bar.close >= bar.open,
      closedAt: bar.closed_at, width: Math.max(1, Math.min(12, step * 0.65)),
    }));
    const digits = high - low < 1 ? 6 : 2;
    const priceTicks = Array.from({ length: 5 }, (_, index) => ({ value: low + (high - low) * index / 4, y: y(low + (high - low) * index / 4), label: (low + (high - low) * index / 4).toFixed(digits) }));
    const timeTicks = [...new Set([0, Math.floor((history.bars.length - 1) / 2), history.bars.length - 1])].map((index) => ({
      x: x(index), label: new Date(history.bars[index].timestamp).toISOString().replace("T", " ").slice(0, 16) + " UTC",
    }));
    return { empty: false, width, height, left, right, top, bottom, innerWidth, innerHeight, step, points, priceTicks, timeTicks,
      plot: { x: left, y: top, width: innerWidth, height: innerHeight }, priceUnit: history.dataset_provenance?.price_unit || "unidade não informada", bars: history.bars.length };
  }
  function analysisPresentation(data) {
    if (!data || data.schema_version !== "b15_candle_analysis_v1" || data.execution_authorized !== false || data.production_eligible !== false || data.orders_sent !== 0 || !["buy", "sell", "hold"].includes(data.action) || !validNumber(data.score) || !validNumber(data.confidence) || !Array.isArray(data.reasons) || !Array.isArray(data.patterns)) {
      throw new Error("Análise contextual inválida.");
    }
    const indicators = data.indicators && typeof data.indicators === "object" ? data.indicators : {};
    const numeric = ["rsi", "atr_pct", "ema_fast", "ema_slow", "macd_normalized", "volume_ratio", "support_20", "resistance_20"];
    return { action: data.action.toUpperCase(), status: String(data.status), score: data.score,
      confidence: data.confidence, confidence_label: "Força do contexto, não probabilidade calibrada",
      rows_used: integer(data.rows_used) ? data.rows_used : 0,
      observed_at: utcMilliseconds(data.observed_at) !== null ? data.observed_at : null,
      data_age_seconds: validNumber(data.data_age_seconds) ? data.data_age_seconds : null,
      missing_intervals_estimate: integer(data.historical_coverage?.missing_intervals_estimate) ? data.historical_coverage.missing_intervals_estimate : null,
      indicators: numeric.filter((key) => validNumber(indicators[key])).map((key) => ({ key, value: indicators[key] })),
      reasons: data.reasons.filter((reason) => typeof reason === "string"), patterns: data.patterns.filter((item) => item && typeof item.name === "string").map((item) => ({ name: item.name, directional: item.directional === true, requires_confirmation: item.requires_confirmation === true })),
      authority: "Sem autorização de execução; Gates/risco permanecem no backend." };
  }
  root.ZIAState = Object.freeze({ validateStatus, reconnectDelay, publicPayload, validateCatalog, validateHistory, candleChart, analysisPresentation, datasetKey, analysisEnabled, TIMEFRAMES, SOURCES });
})(typeof window !== "undefined" ? window : globalThis);

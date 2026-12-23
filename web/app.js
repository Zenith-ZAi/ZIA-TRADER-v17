"use strict";
// Only this module holds a token in browser memory; no persistent storage.
const state = { token: null, user: null, refreshTimer: null, socket: null, reconnectTimer: null, pingTimer: null, attempt: 0, session: 0, statusBusy: false, confirmationToken: null, orderId: null, historyBusy: false, historySeq: 0, historyCatalogSeq: 0, analysisSeq: 0, historyCatalog: null, historyDatasets: new Map(), historyNextCursor: null, historyKey: null, historyVisibleRows: 0 };
const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 6 });
const usd = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "USD", maximumFractionDigits: 2 });
function text(value, fallback = "—") { return value === null || value === undefined || value === "" ? fallback : String(value); }
function utcLabel(value) { return value ? new Date(value).toISOString().replace("T", " ").replace(".000Z", "").slice(0, 16) + " UTC" : "—"; }
function clearTimers() {
  if (state.refreshTimer) window.clearInterval(state.refreshTimer);
  if (state.reconnectTimer) window.clearTimeout(state.reconnectTimer);
  if (state.pingTimer) window.clearInterval(state.pingTimer);
  state.refreshTimer = state.reconnectTimer = state.pingTimer = null;
}
function closeSocket() {
  const socket = state.socket;
  state.socket = null;
  if (socket) { socket.onopen = socket.onmessage = socket.onclose = socket.onerror = null; socket.close(); }
}
function clearAnalysis() {
  $("analysis-summary").hidden = true; $("analysis-error").hidden = true;
  $("analysis-output").textContent = "Selecione um dataset e carregue as velas; a análise não envia ordens.";
  ["analysis-indicators", "analysis-reasons"].forEach((id) => $(id).replaceChildren());
  $("analysis-freshness").textContent = ""; $("analysis-patterns").textContent = "";
}
function clearHistoryData() {
  state.historyNextCursor = null; state.historyKey = null; state.historyVisibleRows = 0;
  $("history-provenance").textContent = ""; $("history-range").textContent = "";
  ["history-db-rows", "history-visible-rows", "history-missing", "history-latest-close"].forEach((id) => $(id).textContent = "—");
  const body = $("history-body"); body.replaceChildren(); const row = document.createElement("tr"), cell = document.createElement("td");
  cell.colSpan = 6; cell.className = "empty"; cell.textContent = "Sem velas carregadas."; row.appendChild(cell); body.appendChild(row);
  $("history-chart").replaceChildren(); $("history-chart").setAttribute("viewBox", "0 0 900 300");
  $("chart-caption").textContent = "Nenhum preço inventado: o gráfico mostra apenas velas retornadas pelo backend.";
  $("history-status").textContent = "Selecione um dataset e carregue as velas; nenhuma vela antiga é mantida.";
  $("history-error").hidden = true; clearAnalysis(); updateHistoryButtons();
}
function clearHistory() {
  state.historyCatalog = null; state.historyDatasets.clear(); state.historyNextCursor = null; state.historyKey = null; state.historyVisibleRows = 0;
  state.historyBusy = false; state.historySeq += 1; state.historyCatalogSeq += 1; state.analysisSeq += 1;
  $("history-dataset").replaceChildren(); const option = document.createElement("option"); option.value = ""; option.textContent = "Sem datasets persistidos"; $("history-dataset").appendChild(option); $("history-dataset").disabled = true;
  $("history-load-button").disabled = true; $("history-older-button").disabled = true; $("analyze-button").disabled = true;
  $("history-status").textContent = "Entre para consultar os candles autenticados."; $("history-error").hidden = true;
  $("history-provenance").textContent = ""; $("history-range").textContent = ""; $("history-count").textContent = "Aguardando catálogo";
  ["history-db-rows", "history-visible-rows", "history-missing", "history-latest-close"].forEach((id) => $(id).textContent = "—");
  $("history-body").replaceChildren(); const row = document.createElement("tr"); const cell = document.createElement("td"); cell.colSpan = 6; cell.className = "empty"; cell.textContent = "Sem velas carregadas."; row.appendChild(cell); $("history-body").appendChild(row);
  $("history-chart").replaceChildren(); $("history-chart").setAttribute("viewBox", "0 0 900 300");
  $("chart-caption").textContent = "Nenhum preço inventado: o gráfico mostra apenas velas retornadas pelo backend.";
  clearAnalysis();
}
function showLogin(message = "") {
  state.session += 1; state.historySeq += 1; state.historyCatalogSeq += 1; state.analysisSeq += 1;
  clearTimers(); closeSocket(); clearHistory();
  state.token = null; state.user = null; state.confirmationToken = null; state.orderId = null; state.statusBusy = false;
  $("dashboard-view").hidden = true; $("login-view").hidden = false;
  $("login-error").hidden = !message; $("login-error").textContent = message;
  $("password").value = ""; $("username").focus();
}
function showDashboard() { $("login-view").hidden = true; $("dashboard-view").hidden = false; $("user-label").textContent = `${text(state.user?.username, "operador")} · ${text(state.user?.auth_mode, "env")}`; }
function toast(message, isError = false) {
  const node = $("toast"); node.textContent = message; node.hidden = false; node.classList.toggle("error", isError);
  window.clearTimeout(toast.timer); toast.timer = window.setTimeout(() => { node.hidden = true; }, 4500);
}
async function api(path, options = {}) {
  const token = state.token;
  if (!token) throw new Error("Sessão encerrada.");
  const headers = { Accept: "application/json", ...(options.headers || {}), Authorization: `Bearer ${token}` };
  const response = await fetch(path, { ...options, headers });
  const raw = await response.text();
  let payload = null;
  try { payload = raw ? JSON.parse(raw) : null; } catch { payload = raw; }
  if (token !== state.token) throw new Error("Resposta de uma sessão anterior ignorada.");
  if (response.status === 401) { showLogin("Sessão expirada. Entre novamente."); throw new Error("Não autorizado."); }
  if (!response.ok) {
    const detail = payload && typeof payload === "object" ? payload.detail : payload;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail || `HTTP ${response.status}`));
  }
  return payload;
}
function setBusy(button, busy, label = "Aguarde...") {
  if (!button) return;
  if (busy) { button.dataset.label = button.textContent; button.textContent = label; button.disabled = true; }
  else { button.textContent = button.dataset.label || button.textContent; button.disabled = false; }
}
function renderJson(node, value) { node.textContent = JSON.stringify(window.ZIAState.publicPayload(value), null, 2); }
function addCell(row, value) { const cell = document.createElement("td"); cell.textContent = text(value); row.appendChild(cell); }
function selectedDataset() {
  const entry = state.historyDatasets.get($("history-dataset").value);
  return entry ? entry.key : null;
}
function historyQuery() {
  const entry = state.historyDatasets.get($("history-dataset").value);
  if (!entry) throw new Error("Selecione um dataset com velas no banco.");
  return { symbol: entry.symbol, timeframe: entry.timeframe, source: entry.source };
}
function updateHistoryButtons() {
  const entry = state.historyDatasets.get($("history-dataset").value);
  $("history-load-button").disabled = state.historyBusy || !entry || entry.closed_rows_total < 1;
  $("history-older-button").disabled = state.historyBusy || !state.historyNextCursor;
  $("analyze-button").disabled = !entry || !window.ZIAState.analysisEnabled(state.historyVisibleRows, state.historyBusy);
  $("history-catalog-button").disabled = state.historyBusy;
  $("history-dataset").disabled = state.historyBusy || !state.historyDatasets.size;
}
async function loadHistoryCatalog() {
  if (!state.token || state.historyBusy) return;
  const session = state.session, sequence = ++state.historyCatalogSeq;
  $("history-error").hidden = true; $("history-status").textContent = "Lendo catálogo autenticado do banco…";
  try {
    const catalog = window.ZIAState.validateCatalog(await api("/market/candles/catalog?limit=100"));
    if (session !== state.session || sequence !== state.historyCatalogSeq) return;
    state.historyCatalog = catalog; state.historyDatasets.clear(); state.historyVisibleRows = 0;
    const previousKey = state.historyKey; const select = $("history-dataset"); select.replaceChildren();
    const available = catalog.datasets.filter((item) => item.closed_rows_total > 0 && window.ZIAState.SOURCES.includes(item.source));
    available.sort((a, b) => (a.source === "binance_public" ? 0 : 1) - (b.source === "binance_public" ? 0 : 1));
    available.forEach((item) => {
      const key = window.ZIAState.datasetKey(item); state.historyDatasets.set(key, { ...item, key });
      const option = document.createElement("option"); option.value = key; option.textContent = `${item.symbol} · ${item.dataset_provenance?.provider || item.source} · ${item.timeframe} · ${item.closed_rows_total} fechadas`; select.appendChild(option);
    });
    $("history-count").textContent = `${catalog.total_datasets} datasets · ${available.reduce((total, item) => total + item.closed_rows_total, 0)} velas fechadas`;
    if (!available.length) {
      state.historyNextCursor = null; state.historyKey = null; updateHistoryButtons();
      $("history-status").textContent = "Banco autenticado sem candles fechados disponíveis. Não há preços inventados para exibir.";
      $("history-chart").replaceChildren(); $("history-chart").setAttribute("viewBox", "0 0 900 300"); return;
    }
    select.disabled = false; select.value = state.historyDatasets.has(previousKey) ? previousKey : window.ZIAState.datasetKey(available[0]);
    if (!state.historyDatasets.has(select.value)) throw new Error("Seleção do dataset indisponível; nenhum dataset foi inferido.");
    updateHistoryButtons(); await loadHistory(false);
  } catch (error) {
    if (session !== state.session || sequence !== state.historyCatalogSeq) return;
    $("history-status").textContent = "Catálogo indisponível; nenhum dataset foi inferido.";
    $("history-error").hidden = false; $("history-error").textContent = `Catálogo: ${error.message}`;
    $("history-load-button").disabled = true; $("history-older-button").disabled = true; $("analyze-button").disabled = true;
    toast(error.message, true);
  }
}
async function loadHistory(older = false) {
  if (!state.token || state.historyBusy) return;
  let query, entry, key;
  try { query = historyQuery(); key = selectedDataset(); entry = state.historyDatasets.get(key); } catch (error) { toast(error.message, true); return; }
  if (older && !state.historyNextCursor) return;
  const session = state.session, sequence = ++state.historySeq, cursor = older ? state.historyNextCursor : null;
  state.historyBusy = true; state.analysisSeq += 1; updateHistoryButtons(); $("history-error").hidden = true;
  $("history-status").textContent = older ? "Carregando página mais antiga…" : "Carregando velas fechadas do banco…";
  const params = new URLSearchParams({ ...query, limit: String(Number($("history-limit").value)) });
  if (cursor) params.set("cursor", cursor);
  try {
    const history = window.ZIAState.validateHistory(await api(`/market/candles?${params.toString()}`), query);
    if (session !== state.session || sequence !== state.historySeq || key !== selectedDataset()) return;
    state.historyNextCursor = history.next_cursor; state.historyKey = key; state.historyVisibleRows = history.bars.length;
    $("history-db-rows").textContent = fmt.format(entry.observed_rows);
    $("history-visible-rows").textContent = fmt.format(history.bars.length);
    $("history-missing").textContent = `≥ ${fmt.format(entry.missing_intervals_estimate)} no intervalo observado`;
    $("history-latest-close").textContent = utcLabel(entry.latest_closed_close_at);
    const provenance = history.dataset_provenance;
    $("history-provenance").textContent = provenance ? `${provenance.provider} (${provenance.provider_symbol}) · preço ${provenance.price_unit} · ${provenance.quote_status}. SHA-256 ${provenance.dataset_sha256.slice(0, 12)}… verificado na ingestão.` : "Fonte não registrada: claim do provedor sem hash de dataset. Somente leitura, sem autorização de execução.";
    $("history-range").textContent = history.bars.length ? `Página ${older ? "mais antiga" : "mais recente"} · ${utcLabel(history.bars[0].timestamp)} → ${utcLabel(history.bars.at(-1).closed_at)}. Abertura em UTC; fechamento = abertura + timeframe.` : "Nenhum candle fechado nesta consulta; sem interpolação.";
    $("history-status").textContent = history.bars.length ? `${history.bars.length} velas fechadas exibidas${history.has_more_older ? " · há páginas mais antigas" : " · fim do histórico consultado"}. Sem preço ao vivo.` : "Sem velas fechadas para esta seleção; nada foi inventado.";
    renderHistoryTable(history.bars); renderHistoryChart(history); clearAnalysis();
  } catch (error) {
    if (session !== state.session || sequence !== state.historySeq) return;
    state.historyNextCursor = null; state.historyVisibleRows = 0; $("history-status").textContent = "Falha de histórico; nenhuma vela inventada.";
    $("history-error").hidden = false; $("history-error").textContent = `Histórico: ${error.message}`; toast(error.message, true);
  } finally {
    if (session === state.session) { state.historyBusy = false; if (sequence === state.historySeq) updateHistoryButtons(); }
  }
}
function renderHistoryTable(bars) {
  const body = $("history-body"); body.replaceChildren();
  if (!bars.length) { const row = document.createElement("tr"), cell = document.createElement("td"); cell.colSpan = 6; cell.className = "empty"; cell.textContent = "Sem velas fechadas."; row.appendChild(cell); body.appendChild(row); return; }
  [...bars].reverse().slice(0, 10).forEach((bar) => {
    const row = document.createElement("tr"); [utcLabel(bar.closed_at), fmt.format(bar.open), fmt.format(bar.high), fmt.format(bar.low), fmt.format(bar.close), fmt.format(bar.volume)].forEach((value) => addCell(row, value)); body.appendChild(row);
  });
}
function svgNode(name, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, String(value))); return node;
}
function renderHistoryChart(history) {
  const svg = $("history-chart"), chart = window.ZIAState.candleChart(history); svg.replaceChildren();
  svg.setAttribute("viewBox", `0 0 ${chart.width} ${chart.height}`);
  svg.setAttribute("aria-label", `OHLC histórico fechado, ${history.symbol}, ${history.source}, ${history.timeframe}, sem execução`);
  if (chart.empty) { $("chart-caption").textContent = "Nenhuma vela fechada retornada pelo backend; sem preço inventado."; return; }
  svg.appendChild(svgNode("rect", { x: chart.plot.x, y: chart.plot.y, width: chart.plot.width, height: chart.plot.height, class: "chart-plot" }));
  chart.priceTicks.forEach((tick) => {
    svg.appendChild(svgNode("line", { x1: chart.plot.x, x2: chart.plot.x + chart.plot.width, y1: tick.y, y2: tick.y, class: "chart-grid" }));
    const label = svgNode("text", { x: 7, y: tick.y + 4, class: "chart-axis" }); label.textContent = tick.label; svg.appendChild(label);
  });
  chart.points.forEach((point, index) => {
    const bar = history.bars[index], group = svgNode("g", { class: point.bullish ? "candle-bull" : "candle-bear" });
    group.appendChild(svgNode("line", { x1: point.x, x2: point.x, y1: point.highY, y2: point.lowY }));
    group.appendChild(svgNode("rect", { x: point.x - point.width / 2, y: point.bodyY, width: point.width, height: point.bodyHeight }));
    const title = svgNode("title"); title.textContent = `${utcLabel(bar.closed_at)} · O ${fmt.format(bar.open)} H ${fmt.format(bar.high)} L ${fmt.format(bar.low)} C ${fmt.format(bar.close)} · Volume ${fmt.format(bar.volume)} (nativo)`; group.appendChild(title); svg.appendChild(group);
  });
  chart.timeTicks.forEach((tick) => { const label = svgNode("text", { x: tick.x, y: chart.height - 10, class: "chart-axis", "text-anchor": "middle" }); label.textContent = tick.label; svg.appendChild(label); });
  $("chart-caption").textContent = `${history.symbol} · ${history.source} · ${history.timeframe} · ${chart.bars} velas fechadas · preço em ${chart.priceUnit}. Volume nativo sem normalização. Histórico, não cotação ao vivo.`;
}
async function analyzeHistory() {
  let query, key;
  try { query = historyQuery(); key = selectedDataset(); } catch (error) { toast(error.message, true); return; }
  const entry = state.historyDatasets.get(key);
  if (!entry || !window.ZIAState.analysisEnabled(state.historyVisibleRows, state.historyBusy)) return toast("São necessárias ao menos 35 velas fechadas visíveis.", true);
  const session = state.session, sequence = ++state.analysisSeq, button = $("analyze-button"); setBusy(button, true, "Analisando…"); $("analysis-error").hidden = true;
  const params = new URLSearchParams({ ...query, limit: String(state.historyVisibleRows) });
  try {
    const raw = await api(`/market/candles/analysis?${params.toString()}`);
    if (session !== state.session || sequence !== state.analysisSeq || key !== selectedDataset()) return;
    const result = window.ZIAState.analysisPresentation(raw); renderJson($("analysis-output"), raw);
    $("analysis-summary").hidden = false; $("analysis-action").textContent = result.action; $("analysis-status").textContent = result.status;
    $("analysis-confidence").textContent = `${(result.confidence * 100).toFixed(1)}%`; $("analysis-rows").textContent = fmt.format(result.rows_used);
    $("analysis-freshness").textContent = `${result.confidence_label}. Fechamento ${utcLabel(result.observed_at)}${result.data_age_seconds === null ? "" : ` · idade ${fmt.format(result.data_age_seconds)} s`}${result.missing_intervals_estimate === null ? "" : ` · lacunas na janela ≥ ${result.missing_intervals_estimate}`}.`;
    $("analysis-indicators").replaceChildren(...result.indicators.map((item) => { const li = document.createElement("li"); li.textContent = `${item.key}: ${fmt.format(item.value)}`; return li; }));
    $("analysis-patterns").textContent = result.patterns.length ? `Padrões não direcionais: ${result.patterns.map((item) => item.name).join(" · ")}; exigem confirmação.` : "Nenhum padrão de vela exibido; ausência não é sinal.";
    $("analysis-reasons").replaceChildren(...result.reasons.map((reason) => { const li = document.createElement("li"); li.textContent = reason; return li; }));
    $("decision-origin").textContent = result.authority;
  } catch (error) {
    if (session !== state.session || sequence !== state.analysisSeq) return;
    $("analysis-summary").hidden = true; $("analysis-error").hidden = false; $("analysis-error").textContent = `Análise: ${error.message}`; toast(error.message, true);
  } finally { if (session === state.session) { setBusy(button, false); if (sequence === state.analysisSeq) updateHistoryButtons(); } }
}
function renderPositions(positions) {
  const body = $("positions-body"); body.replaceChildren(); $("positions-count").textContent = String(positions.length);
  if (!positions.length) { const row = document.createElement("tr"); const cell = document.createElement("td"); cell.colSpan = 5; cell.className = "empty"; cell.textContent = "Nenhuma posição aberta."; row.appendChild(cell); body.appendChild(row); return; }
  positions.forEach((position) => { const row = document.createElement("tr"); addCell(row, position.symbol); addCell(row, fmt.format(position.quantity)); addCell(row, usd.format(position.entry_price)); addCell(row, usd.format(position.current_price)); addCell(row, usd.format(position.unrealized_pnl)); body.appendChild(row); });
}
function renderLogs(logs) {
  const body = $("logs-body"); body.replaceChildren();
  if (!logs.length) { const row = document.createElement("tr"); const cell = document.createElement("td"); cell.colSpan = 4; cell.className = "empty"; cell.textContent = "Sem logs nas últimas 24 horas."; row.appendChild(cell); body.appendChild(row); return; }
  logs.slice(0, 80).forEach((entry) => { const row = document.createElement("tr"); addCell(row, entry.timestamp); addCell(row, entry.level); addCell(row, entry.module); addCell(row, entry.message); body.appendChild(row); });
}
function renderStatus(data) {
  const status = window.ZIAState.validateStatus(data);
  $("balance").textContent = status.balance === null ? "Indisponível" : usd.format(status.balance);
  $("daily-pnl").textContent = status.daily_pnl === null ? "Indisponível" : usd.format(status.daily_pnl);
  $("daily-pnl").style.color = status.daily_pnl !== null && status.daily_pnl < 0 ? "var(--danger)" : "var(--accent)";
  $("exchange-status").textContent = status.broker?.status || status.exchange?.connected ? "Conectada" : "Desconectada";
  $("exchange-mode").textContent = text(status.broker?.mode || status.exchange?.mode, "simulated");
  $("model-status").textContent = status.models ? text(status.model_status) : "Preflight não executado";
  const modelBody = $("model-body"); modelBody.replaceChildren();
  (status.models || [{ model_id: "sem artefatos", result: "BLOCKED" }]).forEach((item) => { const row = document.createElement("tr"); addCell(row, item.model_id); addCell(row, item.model_class); addCell(row, item.model_version); addCell(row, item.result); modelBody.appendChild(row); });
  const gates = status.gate_status;
  $("gate-summary").textContent = `${text(gates.allowed === null ? "não avaliado" : gates.allowed ? "autorizado" : "bloqueado")} · ${text(gates.phase)}`;
  $("gate-body").replaceChildren();
  gates.gates.forEach((item) => { const row = document.createElement("tr"); addCell(row, item.gate_id); addCell(row, item.passed === true ? "PASS" : item.passed === false ? "BLOCK" : "UNVERIFIED"); addCell(row, item.status); addCell(row, item.reason); $("gate-body").appendChild(row); });
  renderJson($("broker-ledger-output"), { broker: status.broker, ledger: status.ledger, safety: status.safety, account_scope: status.account_scope, execution_mode: status.broker?.mode });
  renderPositions(status.open_positions);
  $("safety-state").textContent = `LIVE=${status.safety?.live_trading_enabled} · KILL=${status.safety?.live_kill_switch} · AUTONOMIA=${status.safety?.autonomous_trading_enabled} · NEURAL=${status.safety?.neural_models_enabled} · PRODUÇÃO=NÃO`;
  return status;
}
async function loadStatus() {
  if (!state.token || state.statusBusy || state.socket?.readyState === WebSocket.OPEN) return;
  state.statusBusy = true; setBusy($("refresh-button"), true, "Atualizando..."); $("status-error").hidden = true;
  const session = state.session;
  try {
    const [status, logs] = await Promise.all([api("/system/status"), api("/logs")]);
    if (session !== state.session) return;
    renderStatus(status); renderLogs(Array.isArray(logs.logs) ? logs.logs : []);
  } catch (error) { if (session === state.session) { $("status-error").hidden = false; $("status-error").textContent = `Falha de sincronização: ${error.message}`; toast(error.message, true); } }
  finally { state.statusBusy = false; if (session === state.session) setBusy($("refresh-button"), false); }
}
function scheduleReconnect(session) {
  if (session !== state.session || !state.token || state.reconnectTimer) return;
  const delay = window.ZIAState.reconnectDelay(state.attempt++);
  state.reconnectTimer = window.setTimeout(() => { state.reconnectTimer = null; connectSocket(session); }, delay);
}
function connectSocket(session) {
  if (session !== state.session || !state.token || state.socket || !window.WebSocket) return;
  $("ws-state").textContent = "Conectando…";
  // Browser WS cannot set Authorization headers: ephemeral first frame, not URL.
  const socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/dashboard`); state.socket = socket;
  socket.onopen = () => {
    if (session !== state.session) { socket.close(); return; }
    socket.send(JSON.stringify({ type: "auth", schema_version: "b14_ws_auth_v1", access_token: state.token }));
    state.attempt = 0; $("ws-state").textContent = "WebSocket conectado";
    if (state.pingTimer) window.clearInterval(state.pingTimer);
    state.pingTimer = window.setInterval(() => { if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping" })); }, 20000);
  };
  socket.onmessage = (event) => {
    if (session !== state.session) return;
    try { const message = JSON.parse(event.data); if (message.type !== "snapshot" || message.schema_version !== "b14_operations_ws_v1") throw new Error("Mensagem de status incompatível."); renderStatus(message.status); $("status-error").hidden = true; }
    catch (error) { $("status-error").hidden = false; $("status-error").textContent = error.message; }
  };
  socket.onerror = () => { $("ws-state").textContent = "WebSocket indisponível; usando leitura HTTP"; };
  socket.onclose = () => {
    if (state.socket === socket) state.socket = null;
    if (state.pingTimer) window.clearInterval(state.pingTimer); state.pingTimer = null;
    if (session === state.session) { $("ws-state").textContent = "Reconectando com backoff…"; scheduleReconnect(session); }
  };
}
async function loadMarket() {
  const button = $("market-button"), symbol = $("symbol-input").value.trim(); if (!symbol) return toast("Informe um símbolo.", true);
  setBusy(button, true, "Consultando...");
  try { renderJson($("market-output"), await api(`/market?symbol=${encodeURIComponent(symbol)}`)); }
  catch (error) { renderJson($("market-output"), `Erro: ${error.message}`); toast(error.message, true); }
  finally { setBusy(button, false); }
}
function resetConfirmation() { state.confirmationToken = null; $("confirmation-panel").hidden = true; }
async function submitOrder(event) {
  event.preventDefault(); const button = $("order-button"); setBusy(button, true, "Solicitando..."); resetConfirmation();
  const payload = { symbol: $("order-symbol").value.trim(), action: $("order-action").value, quantity: Number($("order-quantity").value), price: Number($("order-price").value), order_type: "limit", source: "manual" };
  try {
    const data = await api("/order", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    renderJson($("order-output"), data); state.orderId = data?.execution?.order_id || data?.execution?.client_order_id || null;
    if (data?.confirmation_token) { state.confirmationToken = data.confirmation_token; $("confirmation-panel").hidden = false; $("confirmation-output").textContent = "Revise o resultado acima. O backend revalidará G1–G12, risco e reconciliação ao aprovar."; }
    await loadStatus();
  } catch (error) { renderJson($("order-output"), `Erro: ${error.message}`); toast(error.message, true); }
  finally { setBusy(button, false); }
}
async function confirmOrder(approved) {
  if (!state.confirmationToken) return; const token = state.confirmationToken; resetConfirmation(); const button = approved ? $("confirm-button") : $("cancel-button"); setBusy(button, true, approved ? "Aprovando..." : "Cancelando...");
  try {
    const data = await api("/order/confirm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirmation_token: token, approved }) });
    renderJson($("order-output"), data); state.orderId = data?.execution?.order_id || data?.execution?.client_order_id || null; await loadStatus();
  } catch (error) { renderJson($("order-output"), `Erro: ${error.message}`); toast(error.message, true); }
  finally { setBusy(button, false); }
}
async function cancelSubmittedOrder() {
  if (!state.orderId) return toast("Nenhuma ordem com identificador recebido do backend.", true);
  const button = $("order-cancel-submit"); setBusy(button, true, "Cancelando...");
  try { const data = await api("/order/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ order_id: state.orderId, symbol: $("order-symbol").value.trim() }) }); renderJson($("order-output"), data); await loadStatus(); }
  catch (error) { renderJson($("order-output"), `Erro: ${error.message}`); toast(error.message, true); }
  finally { setBusy(button, false); }
}
async function login(event) {
  event.preventDefault(); const button = $("login-button"); setBusy(button, true, "Entrando..."); $("login-error").hidden = true;
  try {
    const body = new URLSearchParams({ username: $("username").value.trim(), password: $("password").value });
    const response = await fetch("/token", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" }, body });
    const raw = await response.text(); let data = {}; try { data = raw ? JSON.parse(raw) : {}; } catch { data = {}; }
    if (!response.ok || !data.access_token) throw new Error(typeof data.detail === "string" ? data.detail : "Credenciais inválidas.");
    const session = ++state.session; state.token = data.access_token;
    try { state.user = await api("/users/me"); } catch (error) { if (session === state.session) showLogin(error.message); return; }
    if (session !== state.session) return;
    showDashboard(); await loadStatus(); if (session !== state.session) return;
    await loadHistoryCatalog(); if (session !== state.session) return;
    state.refreshTimer = window.setInterval(loadStatus, 5000); connectSocket(session); toast("Conectado ao Sandbox.");
  } catch (error) { showLogin(error.message || "Falha no login."); }
  finally { setBusy(button, false); }
}
async function logout() {
  const token = state.token, session = state.session;
  try { if (token && state.user?.auth_mode === "database") await api("/auth/logout", { method: "POST" }); } catch { /* discard local token on expiry */ }
  if (session === state.session) showLogin("Sessão encerrada.");
}
function bind() {
  $("login-form").addEventListener("submit", login); $("logout-button").addEventListener("click", logout); $("refresh-button").addEventListener("click", loadStatus);
  $("market-button").addEventListener("click", loadMarket); $("analyze-button").addEventListener("click", analyzeHistory); $("order-form").addEventListener("submit", submitOrder);
  $("confirm-button").addEventListener("click", () => confirmOrder(true)); $("cancel-button").addEventListener("click", () => confirmOrder(false)); $("order-cancel-submit").addEventListener("click", cancelSubmittedOrder);
  $("logs-button").addEventListener("click", loadStatus);
  $("history-catalog-button").addEventListener("click", loadHistoryCatalog); $("history-load-button").addEventListener("click", () => loadHistory(false)); $("history-older-button").addEventListener("click", () => loadHistory(true));
  $("history-dataset").addEventListener("change", () => { state.historySeq += 1; state.analysisSeq += 1; clearHistoryData(); });
  $("history-limit").addEventListener("change", () => { state.historySeq += 1; state.analysisSeq += 1; clearHistoryData(); });
  $("symbol-input").addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); loadMarket(); } });
  window.addEventListener("beforeunload", () => { closeSocket(); clearTimers(); state.token = null; state.session += 1; state.historySeq += 1; state.analysisSeq += 1; });
}
document.addEventListener("DOMContentLoaded", () => { bind(); showLogin(); });

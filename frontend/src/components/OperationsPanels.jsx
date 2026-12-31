import React, { useState, useCallback, useEffect } from 'react';
import axiosInstance, { apiErrorMessage } from '../utils/axiosConfig';

function OperationsPanels({ activePanel, status }) {
    const [marketData, setMarketData] = useState(null);
    const [decisions, setDecisions] = useState(null);
    const [ledgerStatus, setLedgerStatus] = useState(null);
    const [sessions, setSessions] = useState(null);
    const [logs, setLogs] = useState(null);
    const [health, setHealth] = useState(null);
    const [panelMessage, setPanelMessage] = useState('');
    const [panelError, setPanelError] = useState('');
    const [killReason, setKillReason] = useState('');
    const [busy, setBusy] = useState(false);
    // B19.5: GET /market requires `symbol`; default to the configured broker symbol.
    const [marketSymbol, setMarketSymbol] = useState(
        (status?.broker?.symbol || status?.symbol || 'BTCUSDT').toString().toUpperCase()
    );

    const loadPanel = useCallback(async () => {
        setPanelError('');
        setPanelMessage('');
        try {
            if (activePanel === 'market') {
                const [mkt, dec] = await Promise.allSettled([
                    axiosInstance.get('/market', { params: { symbol: marketSymbol } }),
                    axiosInstance.get('/decisions'),
                ]);
                if (mkt.status === 'fulfilled') setMarketData(mkt.value.data);
                if (dec.status === 'fulfilled') setDecisions(dec.value.data);
                if (mkt.status === 'rejected' && dec.status === 'rejected') {
                    setPanelError(apiErrorMessage(mkt.reason));
                }
            } else if (activePanel === 'ledger') {
                const { data } = await axiosInstance.get('/ledger/status');
                setLedgerStatus(data);
            } else if (activePanel === 'security') {
                const { data } = await axiosInstance.get('/auth/sessions');
                setSessions(data);
            } else if (activePanel === 'emergency') {
                const [hz, lg] = await Promise.allSettled([
                    axiosInstance.get('/healthz'),
                    axiosInstance.get('/logs'),
                ]);
                if (hz.status === 'fulfilled') setHealth(hz.value.data);
                if (lg.status === 'fulfilled') setLogs(lg.value.data);
            }
        } catch (err) {
            setPanelError(apiErrorMessage(err));
        }
    }, [activePanel, marketSymbol]);

    useEffect(() => {
        if (['market', 'ledger', 'security', 'emergency'].includes(activePanel)) {
            loadPanel();
        }
    }, [activePanel, loadPanel]);

    const requestPasskeyRegistration = async () => {
        setBusy(true);
        setPanelError('');
        setPanelMessage('');
        try {
            const { data } = await axiosInstance.post('/passkey/registration/options', {});
            setPanelMessage(
                data?.challenge
                    ? 'Desafio WebAuthn recebido do backend. Conclua o registro com um autenticador compatível.'
                    : 'Resposta de passkey recebida do backend.'
            );
        } catch (err) {
            setPanelError(apiErrorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    const requestPasskeyAuth = async () => {
        setBusy(true);
        setPanelError('');
        setPanelMessage('');
        try {
            const { data } = await axiosInstance.post('/passkey/authentication/options', {});
            setPanelMessage(
                data?.challenge
                    ? 'Desafio de autenticação WebAuthn gerado pelo backend.'
                    : 'Resposta de autenticação passkey recebida.'
            );
        } catch (err) {
            setPanelError(apiErrorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    const requestMfaEnroll = async () => {
        setBusy(true);
        setPanelError('');
        setPanelMessage('');
        try {
            await axiosInstance.post('/auth/mfa/enroll', {});
            setPanelMessage('Solicitação de enrollment MFA TOTP aceita pelo backend.');
        } catch (err) {
            setPanelError(apiErrorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    const triggerKillSwitch = async (e) => {
        e.preventDefault();
        if (killReason.trim().length < 3) {
            setPanelError('Informe um motivo com pelo menos 3 caracteres.');
            return;
        }
        setBusy(true);
        setPanelError('');
        setPanelMessage('');
        try {
            await axiosInstance.post('/admin/kill-switch', { reason: killReason.trim() });
            setPanelMessage('Kill switch acionado com confirmação do backend.');
            setKillReason('');
        } catch (err) {
            setPanelError(apiErrorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    const stopEngines = async () => {
        setBusy(true);
        setPanelError('');
        setPanelMessage('');
        try {
            await axiosInstance.post('/trading/stop', {});
            setPanelMessage('Parada de motores solicitada ao backend.');
        } catch (err) {
            setPanelError(apiErrorMessage(err));
        } finally {
            setBusy(false);
        }
    };

    if (activePanel === 'market') {
        const decisionList = Array.isArray(decisions) ? decisions : (decisions?.decisions || []);
        return (
            <section className="content-section" id="market">
                <h3>Mercado &amp; Decisões de IA</h3>
                {panelError && <div className="error-message" role="alert">{panelError}</div>}
                <label htmlFor="market-symbol">Símbolo</label>{' '}
                <input
                    id="market-symbol"
                    value={marketSymbol}
                    onChange={(e) => setMarketSymbol(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 24))}
                    maxLength={24}
                />
                {marketData ? (
                    <>
                        <p>
                            <strong>{marketData.symbol}</strong>
                            {marketData.market?.price ? ` · preço ${marketData.market.price}` : ''}
                            {marketData.order_book?.bids?.[0] ? ` · bid ${marketData.order_book.bids[0][0]}` : ''}
                            {marketData.order_book?.asks?.[0] ? ` · ask ${marketData.order_book.asks[0][0]}` : ''}
                        </p>
                        <details>
                            <summary>Payload completo (sem dados simulados)</summary>
                            <pre>{JSON.stringify(marketData, null, 2)}</pre>
                        </details>
                    </>
                ) : (
                    <p>Snapshot de mercado indisponível (nenhum dado é inventado).</p>
                )}
                <h4>Últimas decisões registradas ({decisionList.length})</h4>
                {decisionList.length === 0 ? (
                    <p>Nenhuma decisão de IA registrada nesta sessão.</p>
                ) : (
                    <ul>
                        {decisionList.slice(0, 10).map((item, idx) => (
                            <li key={item.snapshot_id || item.id || idx}>
                                <strong>{item.symbol || '—'}</strong> · ação: {item.action || item.effective_action || 'HOLD'} · status: {item.status || '—'}
                            </li>
                        ))}
                    </ul>
                )}
            </section>
        );
    }

    if (activePanel === 'ledger') {
        const authLedger = ledgerStatus?.authoritative_ledger;
        const runtimeLedger = ledgerStatus?.runtime_ledger;
        return (
            <section className="content-section" id="ledger">
                <h3>Ledger Financeiro &amp; Reconciliação</h3>
                {panelError && <div className="error-message" role="alert">{panelError}</div>}
                {ledgerStatus ? (
                    <div>
                        <p><strong>Runtime ledger:</strong> {runtimeLedger?.status || '—'} · posições abertas: {runtimeLedger?.open_positions ?? '—'} · fills reais de exchange: {String(Boolean(runtimeLedger?.real_exchange_fills))}</p>
                        <p><strong>Authoritative ledger (schema {authLedger?.schema_revision || '—'}):</strong> append-only={String(Boolean(authLedger?.append_only))} · escopos={authLedger?.scopes ?? 0} · fatos={authLedger?.facts ?? 0} · fechamentos={authLedger?.period_closures ?? 0}</p>
                        <p><strong>Isolamento de evidências:</strong> simulado, backtest, testnet e produção mantidos estritamente separados (fail-closed em ausência/divergência).</p>
                    </div>
                ) : (
                    <p>Carregando status do ledger...</p>
                )}
            </section>
        );
    }

    if (activePanel === 'security') {
        const sessionList = Array.isArray(sessions) ? sessions : (sessions?.sessions || []);
        return (
            <section className="content-section" id="security">
                <h3>Sessões, MFA &amp; WebAuthn Passkeys</h3>
                {panelError && <div className="error-message" role="alert">{panelError}</div>}
                {panelMessage && <div className="status-message" role="status">{panelMessage}</div>}
                <p>Segredos e chaves privadas nunca são exibidos ou armazenados em localStorage.</p>
                <div className="security-actions">
                    <button type="button" onClick={requestMfaEnroll} disabled={busy}>Iniciar MFA TOTP</button>
                    <button type="button" onClick={requestPasskeyRegistration} disabled={busy}>Registrar Passkey (WebAuthn)</button>
                    <button type="button" onClick={requestPasskeyAuth} disabled={busy}>Autenticar com Passkey</button>
                </div>
                <h4>Sessões ativas ({sessionList.length})</h4>
                {sessionList.length === 0 ? (
                    <p>Sessões persistidas disponíveis apenas quando AUTH_MODE=database está ativo no backend.</p>
                ) : (
                    <ul>
                        {sessionList.map((s) => (
                            <li key={s.id || s.session_id}>{s.id || s.session_id} · expira: {s.expires_at || '—'}</li>
                        ))}
                    </ul>
                )}
            </section>
        );
    }

    if (activePanel === 'emergency') {
        const logItems = logs?.logs || [];
        return (
            <section className="content-section" id="emergency">
                <h3>Saúde do Sistema &amp; Controles de Emergência</h3>
                {panelError && <div className="error-message" role="alert">{panelError}</div>}
                {panelMessage && <div className="status-message" role="status">{panelMessage}</div>}
                <p><strong>Healthz:</strong> {health ? (health.status || 'ok') : '—'} · <strong>Ambiente:</strong> {status?.safety?.environment || '—'} · <strong>Live Trading:</strong> {String(Boolean(status?.safety?.live_trading_enabled))}</p>
                <form onSubmit={triggerKillSwitch} className="emergency-form">
                    <label htmlFor="kill-reason">Acionar Kill Switch (requer papel admin):</label>
                    <input
                        id="kill-reason"
                        value={killReason}
                        onChange={(e) => setKillReason(e.target.value)}
                        placeholder="Motivo operacional (mín. 3 caracteres)"
                        disabled={busy}
                    />
                    <button type="submit" disabled={busy}>Acionar Kill Switch</button>
                    <button type="button" onClick={stopEngines} disabled={busy}>Parar Motores</button>
                </form>
                <h4>Logs recentes (24h · {logItems.length})</h4>
                {logItems.length === 0 ? (
                    <p>Nenhum log operacional nas últimas 24 horas.</p>
                ) : (
                    <ul>
                        {logItems.slice(0, 15).map((item, idx) => (
                            <li key={`${item.timestamp}-${idx}`}>
                                [{item.level}] {item.module}: {item.message}
                            </li>
                        ))}
                    </ul>
                )}
            </section>
        );
    }

    return null;
}

export default OperationsPanels;

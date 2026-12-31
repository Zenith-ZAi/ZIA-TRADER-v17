import React, { useState, useEffect, useCallback, useRef } from 'react';
import Header from '../components/Header';
import Sidebar from '../components/Sidebar';
import MainContent from '../components/MainContent';
import ExchangeMenu from '../components/ExchangeMenu';
import OperationsPanels from '../components/OperationsPanels';
import { useAuth } from '../context/AuthContext';
import axiosInstance, { apiErrorMessage, TOKEN_KEY } from '../utils/axiosConfig';
import { dashboardWebSocketUrl } from '../utils/apiConfig';
import '../styles/Dashboard.css';

const POLL_MS = 15000;

function Dashboard() {
    const { logout, user } = useAuth();
    const [status, setStatus] = useState(null);
    const [error, setError] = useState('');
    const [wsState, setWsState] = useState('desconectado');
    const [activePanel, setActivePanel] = useState('status');
    const socketRef = useRef(null);

    const loadStatus = useCallback(async () => {
        try {
            // GET /system/status -> authoritative_operations_status (api/runtime_services.py)
            const { data } = await axiosInstance.get('/system/status');
            setStatus(data);
            setError('');
        } catch (err) {
            setError(apiErrorMessage(err));
        }
    }, []);

    useEffect(() => {
        loadStatus();
        const timer = setInterval(loadStatus, POLL_MS);
        return () => clearInterval(timer);
    }, [loadStatus]);

    // WS /ws/dashboard (api/routers/engines.py). Token NUNCA na URL.
    // O servidor espera como 1º frame {type:"auth", schema_version:"b14_ws_auth_v1", access_token}
    // após o 101 (B19.1) e fecha conexões ociosas após 30 s: keepalive a cada 20 s.
    useEffect(() => {
        let closed = false;
        let keepAlive = null;
        try {
            const socket = new WebSocket(dashboardWebSocketUrl());
            socketRef.current = socket;
            setWsState('conectando');
            socket.onopen = () => {
                socket.send(JSON.stringify({
                    type: 'auth',
                    schema_version: 'b14_ws_auth_v1',
                    access_token: sessionStorage.getItem(TOKEN_KEY),
                }));
                setWsState('conectado');
                keepAlive = setInterval(() => {
                    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'ping' }));
                }, 20000);
            };
            socket.onmessage = (event) => {
                try {
                    const message = JSON.parse(event.data);
                    if (message.type === 'snapshot' && message.status) setStatus(message.status);
                } catch { /* mensagem não-JSON é ignorada */ }
            };
            socket.onclose = () => {
                if (keepAlive) clearInterval(keepAlive);
                if (!closed) setWsState('polling');
            };
            socket.onerror = () => setWsState('polling');
        } catch {
            setWsState('polling');
        }
        return () => {
            closed = true;
            if (keepAlive) clearInterval(keepAlive);
            socketRef.current?.close();
        };
    }, []);

    const safety = status?.safety;
    const brokerMode = String(status?.broker?.mode || '').toLowerCase();
    const envBadge = safety?.live_trading_enabled
        ? 'LIVE'
        : (brokerMode === 'backtest'
            ? 'BACKTEST'
            : (brokerMode === 'testnet' ? 'TESTNET' : 'SIMULATED'));

    return (
        <div className="dashboard">
            <Header onLogout={logout} userName={user?.username || 'usuário'} />
            {safety && (
                <div className="safety-bar" role="status">
                    <span className={`env-badge env-${envBadge.toLowerCase()}`} aria-label={`Ambiente ${envBadge}`}>{envBadge}</span>
                    {' '}·{' '}
                    <span className={safety.live_trading_enabled ? 'live-badge live-on' : 'live-badge live-off'}
                          aria-label={safety.live_trading_enabled ? 'LIVE habilitado' : 'LIVE desabilitado'}>
                        {safety.live_trading_enabled ? 'LIVE ON' : 'LIVE OFF'}
                    </span>
                    {' '}·{' '} · LIVE={String(safety.live_trading_enabled)} · KILL={String(safety.live_kill_switch)} · AUTONOMIA={String(safety.autonomous_trading_enabled)} · MANUAL={String(safety.manual_trading_enabled)} · NEURAL={String(safety.neural_models_enabled)} · WS={wsState}
                </div>
            )}
            <div className="dashboard-container">
                <Sidebar activePanel={activePanel} onSelectPanel={setActivePanel} />
                <div className="dashboard-content">
                    {error && <div className="error-message" role="alert">{error}</div>}
                    {activePanel === 'status' && <MainContent status={status} />}
                    {activePanel === 'exchanges' && <ExchangeMenu />}
                    {['market', 'ledger', 'security', 'emergency'].includes(activePanel) && (
                        <OperationsPanels activePanel={activePanel} status={status} />
                    )}
                </div>
            </div>
        </div>
    );
}

export default Dashboard;

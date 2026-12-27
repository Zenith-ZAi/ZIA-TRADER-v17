// Base URL da API FastAPI.
// Padrão: mesma origem (nginx principal encaminha /token, /users, /system, ... ao backend).
// Produção/outra origem: VITE_API_BASE_URL=https://staging.exemplo.com (sem barra final).
const raw = import.meta.env.VITE_API_BASE_URL ?? '';
export const API_BASE_URL = String(raw).replace(/\/+$/, '');

// Endpoint WebSocket do dashboard (B19.1: aceita só primeiro frame de auth, não ?token=).
export function dashboardWebSocketUrl() {
    if (API_BASE_URL) {
        return API_BASE_URL.replace(/^http/, 'ws') + '/ws/dashboard';
    }
    const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${scheme}//${window.location.host}/ws/dashboard`;
}

// Provedores suportados pelo backend (EXCHANGE_CREDENTIAL_PROVIDER no vault; padrão binance).
// Kraken/Coinbase existiam no PR #49, mas não há adaptador nem cofre no backend.
export const SUPPORTED_EXCHANGES = [
    { id: 'binance', name: 'Binance' },
];

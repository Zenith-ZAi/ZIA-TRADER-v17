import axios from 'axios';
import { API_BASE_URL } from './apiConfig';

export const TOKEN_KEY = 'zia.authToken';

const axiosInstance = axios.create({
    baseURL: API_BASE_URL,
    timeout: 15000,
});

axiosInstance.interceptors.request.use((config) => {
    const token = sessionStorage.getItem(TOKEN_KEY);
    if (token) {
        config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
});

// Sessão expirada/revogada: descarta o token e devolve o usuário ao login.
axiosInstance.interceptors.response.use(
    (response) => response,
    (error) => {
        const url = error.config?.url || '';
        if (error.response?.status === 401 && url !== '/token') {
            sessionStorage.removeItem(TOKEN_KEY);
            window.dispatchEvent(new Event('zia:session-expired'));
        }
        return Promise.reject(error);
    }
);

export function apiErrorMessage(error) {
    const detail = error?.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (detail && typeof detail === 'object') return detail.message || detail.code || 'Erro na API';
    if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg;
    return error?.message || 'Erro de rede';
}

export default axiosInstance;

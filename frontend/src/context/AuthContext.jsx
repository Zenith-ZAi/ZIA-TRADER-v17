import React, { createContext, useState, useContext, useCallback, useMemo, useEffect } from 'react';
import axiosInstance, { TOKEN_KEY } from '../utils/axiosConfig';

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
    const [user, setUser] = useState(null);
    const [isAuthenticated, setIsAuthenticated] = useState(Boolean(sessionStorage.getItem(TOKEN_KEY)));
    const [isLoading, setIsLoading] = useState(false);
    const [error, setError] = useState(null);

    const clearError = useCallback(() => setError(null), []);

    const loadIdentity = useCallback(async () => {
        // GET /users/me -> {username, roles} (api/routers/auth.py)
        const { data } = await axiosInstance.get('/users/me');
        setUser(data);
        setIsAuthenticated(true);
        return data;
    }, []);

    const login = useCallback(async (username, password) => {
        setIsLoading(true);
        clearError();
        try {
            if (!username || !password) throw new Error('Usuário e senha são obrigatórios');
            // POST /token é OAuth2PasswordRequestForm (form-urlencoded), não JSON.
            const form = new URLSearchParams({ username, password });
            const { data } = await axiosInstance.post('/token', form, {
                headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
            });
            sessionStorage.setItem(TOKEN_KEY, data.access_token);
            await loadIdentity();
        } catch (err) {
            sessionStorage.removeItem(TOKEN_KEY);
            setIsAuthenticated(false);
            setUser(null);
            const status = err.response?.status;
            const message = status === 401 ? 'Usuário ou senha inválidos'
                : status === 503 ? 'Autenticação não configurada no servidor'
                    : err.message;
            setError(message);
            throw new Error(message);
        } finally {
            setIsLoading(false);
        }
    }, [clearError, loadIdentity]);

    const logout = useCallback(() => {
        // Modo env: JWT stateless (sem revogação server-side); descartar no cliente.
        sessionStorage.removeItem(TOKEN_KEY);
        clearError();
        setUser(null);
        setIsAuthenticated(false);
    }, [clearError]);

    // Restaura a identidade a partir do token de sessão e reage à expiração (401).
    useEffect(() => {
        if (sessionStorage.getItem(TOKEN_KEY)) {
            loadIdentity().catch(() => logout());
        }
        window.addEventListener('zia:session-expired', logout);
        return () => window.removeEventListener('zia:session-expired', logout);
    }, [loadIdentity, logout]);

    const value = useMemo(() => ({
        user, isAuthenticated, isLoading, error, login, logout, clearError,
    }), [user, isAuthenticated, isLoading, error, login, logout, clearError]);

    return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = () => {
    const context = useContext(AuthContext);
    if (!context) throw new Error('useAuth deve ser usado dentro de AuthProvider');
    return context;
};

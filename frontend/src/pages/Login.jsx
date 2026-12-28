import React, { useEffect, useState } from 'react';
import { useAuth } from '../context/AuthContext';
import '../styles/Login.css';

function Login() {
    const { login, isLoading, error, clearError } = useAuth();
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [localError, setLocalError] = useState('');

    useEffect(() => {
        clearError();
    }, [clearError]);

    const handleSubmit = async (e) => {
        e.preventDefault();
        setLocalError('');
        try {
            await login(username.trim(), password);
        } catch (err) {
            setLocalError(err.message);
        }
    };

    return (
        <div className="login-container">
            <div className="login-box">
                <div className="login-header">
                    <h1>ZIA Trader</h1>
                    <p>Dashboard · autenticação do backend</p>
                </div>
                <form onSubmit={handleSubmit} className="login-form">
                    <div className="form-group">
                        <label htmlFor="username">Usuário</label>
                        <input
                            id="username" name="username" autoComplete="username"
                            value={username} onChange={(e) => setUsername(e.target.value)}
                            placeholder="nome de usuário" disabled={isLoading} required
                        />
                    </div>
                    <div className="form-group">
                        <label htmlFor="password">Senha</label>
                        <input
                            type="password" id="password" name="password" autoComplete="current-password"
                            value={password} onChange={(e) => setPassword(e.target.value)}
                            placeholder="••••••••" disabled={isLoading} required
                        />
                    </div>
                    {(error || localError) && (
                        <div className="error-message" role="alert">{error || localError}</div>
                    )}
                    <button type="submit" className="login-button" disabled={isLoading}>
                        {isLoading ? 'Entrando...' : 'Entrar'}
                    </button>
                </form>
                <div className="login-footer">
                    <p>Negociação ao vivo desabilitada nesta versão.</p>
                </div>
            </div>
        </div>
    );
}

export default Login;

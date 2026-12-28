import React, { useState, useEffect, useCallback } from 'react';
import { exchangeService } from '../services/exchangeService';
import { SUPPORTED_EXCHANGES } from '../utils/apiConfig';
import { apiErrorMessage } from '../utils/axiosConfig';
import '../styles/ExchangeMenu.css';

function ExchangeMenu() {
    const [credentials, setCredentials] = useState([]);
    const [exchange, setExchange] = useState(SUPPORTED_EXCHANGES[0]?.id || 'binance');
    const [environment, setEnvironment] = useState('testnet');
    const [accountLabel, setAccountLabel] = useState('conta-paper');
    const [apiKey, setApiKey] = useState('');
    const [apiSecret, setApiSecret] = useState('');
    const [isLoading, setIsLoading] = useState(false);
    const [error, setError] = useState('');
    const [notice, setNotice] = useState('');

    const loadCredentials = useCallback(async () => {
        try {
            setCredentials(await exchangeService.list());
            setError('');
        } catch (err) {
            // 503 database_auth_not_enabled: cofre exige AUTH_MODE=database.
            setError(apiErrorMessage(err));
        }
    }, []);

    useEffect(() => {
        loadCredentials();
    }, [loadCredentials]);

    const handleSubmit = async (e) => {
        e.preventDefault();
        setError('');
        setNotice('');
        if (!apiKey || !apiSecret) {
            setError('Informe API Key e API Secret');
            return;
        }
        setIsLoading(true);
        try {
            await exchangeService.create({ exchange, environment, accountLabel, apiKey, apiSecret });
            setApiKey('');
            setApiSecret('');
            setNotice('Credencial cifrada e salva no cofre.');
            await loadCredentials();
        } catch (err) {
            setError(apiErrorMessage(err));
        } finally {
            setIsLoading(false);
        }
    };

    const handleValidate = async (id) => {
        setError('');
        try {
            const result = await exchangeService.validate(id);
            setNotice(result?.passed ? 'Validação aprovada pela exchange.' : `Validação recusada (${result?.status || 'sem detalhes'}).`);
        } catch (err) {
            setError(apiErrorMessage(err));
        }
    };

    const handleRemove = async (id) => {
        if (!window.confirm('Remover esta credencial do cofre?')) return;
        try {
            await exchangeService.remove(id);
            await loadCredentials();
        } catch (err) {
            setError(apiErrorMessage(err));
        }
    };

    return (
        <section className="exchange-menu" id="exchanges">
            <div className="exchange-header">
                <h2>Credenciais de exchange</h2>
                <p>Os segredos são cifrados no cofre do backend e nunca são exibidos de volta.</p>
            </div>
            <form onSubmit={handleSubmit} className="exchange-form">
                <div className="form-group">
                    <label htmlFor="exchange">Exchange</label>
                    <select id="exchange" value={exchange} onChange={(e) => setExchange(e.target.value)} disabled={isLoading}>
                        {SUPPORTED_EXCHANGES.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                    </select>
                </div>
                <div className="form-group">
                    <label htmlFor="environment">Ambiente</label>
                    <select id="environment" value={environment} onChange={(e) => setEnvironment(e.target.value)} disabled={isLoading}>
                        <option value="testnet">Testnet</option>
                        <option value="demo">Demo</option>
                    </select>
                </div>
                <div className="form-group">
                    <label htmlFor="accountLabel">Rótulo da conta</label>
                    <input id="accountLabel" value={accountLabel} onChange={(e) => setAccountLabel(e.target.value)} disabled={isLoading} minLength={2} required />
                </div>
                <div className="form-group">
                    <label htmlFor="apiKey">API Key</label>
                    <input type="password" id="apiKey" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} disabled={isLoading} />
                </div>
                <div className="form-group">
                    <label htmlFor="apiSecret">API Secret</label>
                    <input type="password" id="apiSecret" autoComplete="off" value={apiSecret} onChange={(e) => setApiSecret(e.target.value)} disabled={isLoading} />
                </div>
                {error && <div className="error-message" role="alert">{error}</div>}
                {notice && <div className="success-message" role="status">{notice}</div>}
                <button type="submit" className="btn-connect" disabled={isLoading}>
                    {isLoading ? 'Salvando...' : 'Salvar no cofre'}
                </button>
            </form>
            <div className="exchange-list">
                <h3>Credenciais cadastradas</h3>
                {credentials.length === 0 ? (
                    <p className="no-exchanges">Nenhuma credencial cadastrada.</p>
                ) : (
                    <div className="exchanges-grid">
                        {credentials.map((cred) => (
                            <div key={cred.credential_id} className="exchange-card">
                                <div className="exchange-info">
                                    <span className="exchange-name">{cred.account_label}</span>
                                    <span className="exchange-status">{cred.exchange} · {cred.environment}</span>
                                </div>
                                <button type="button" onClick={() => handleValidate(cred.credential_id)} className="btn-validate">Validar</button>
                                <button type="button" onClick={() => handleRemove(cred.credential_id)} className="btn-disconnect">Remover</button>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </section>
    );
}

export default ExchangeMenu;

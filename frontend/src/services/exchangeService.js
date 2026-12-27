import axiosInstance from '../utils/axiosConfig';

// Contrato real do backend (api/routers/exchange_credentials.py, prefixo /exchange-credentials).
// O cofre cifra a credencial e devolve apenas metadados; o segredo nunca volta na resposta.
export const exchangeService = {
    list: async () => {
        const { data } = await axiosInstance.get('/exchange-credentials');
        return Array.isArray(data) ? data : [];
    },
    create: async ({ exchange, environment, accountLabel, apiKey, apiSecret }) => {
        const { data } = await axiosInstance.post('/exchange-credentials', {
            exchange,
            environment,
            account_label: accountLabel,
            api_key: apiKey,
            api_secret: apiSecret,
        });
        return data;
    },
    validate: async (credentialId) => {
        const { data } = await axiosInstance.post(
            `/exchange-credentials/${encodeURIComponent(credentialId)}/validate`,
        );
        return data;
    },
    remove: async (credentialId) => {
        await axiosInstance.delete(`/exchange-credentials/${encodeURIComponent(credentialId)}`);
    },
};

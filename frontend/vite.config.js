import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Em produção o bundle é servido em /app/ pelo nginx do frontend (Dockerfile.frontend).
// A API fica na mesma origem (nginx principal -> backend); VITE_API_BASE_URL sobrescreve.
const API_PATHS = [
    'token', 'users', 'auth', 'exchange-credentials', 'system', 'dashboard', 'status',
    'market', 'logs', 'decisions', 'integrations', 'models', 'order', 'admin', 'core',
];

const apiProxy = Object.fromEntries(API_PATHS.map((p) => [`^/${p}(/|$)`, {
    target: 'http://127.0.0.1:8000',
    changeOrigin: true,
}]));

export default defineConfig({
    plugins: [react()],
    base: '/app/',
    server: {
        port: 5173,
        strictPort: true,
        proxy: {
            '/ws/': { target: 'ws://127.0.0.1:8000', ws: true, changeOrigin: true },
            ...apiProxy,
        },
    },
    build: {
        outDir: 'dist',
        sourcemap: false,
        // Vite 8 (rolldown) faz o code-splitting padrão; manualChunks objeto não é suportado.
    },
});

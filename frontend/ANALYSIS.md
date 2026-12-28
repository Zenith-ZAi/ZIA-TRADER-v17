# Auditoria do frontend React (origem: PR #49)

A versão original do PR #49 declarava "PRONTO PARA PRODUÇÃO". Essa declaração **não era sustentada por evidência**: o PR não tinha CI e o código não falava com o backend real. A tabela abaixo registra o que foi corrigido na branch `upgrade/b19-repository-consolidation`.

| Área | PR #49 (antes) | Integração (agora) |
|---|---|---|
| Base URL da API | `'/api'` + rewrite que removia `/api` (não funciona atrás do nginx) | Mesma origem por padrão; `VITE_API_BASE_URL` opcional (`src/utils/apiConfig.js`) |
| Login | `fetch('/api/token')` com validação de e-mail (backend usa `username`) | `POST /token` form-urlencoded com `username`; `GET /users/me` para papéis |
| Sessão | Token em `localStorage`; 401 redirecionava para `/login` (rota inexistente) | Token em `sessionStorage`; 401 → evento de expiração → tela de login |
| Exchanges | `/exchanges/binance/connect`, `/exchanges/connected`, Kraken/Coinbase (inexistentes no backend) | `/exchange-credentials` real (criar, listar, validar, remover), só Binance |
| Dashboard | Métricas fixas (`Métrica 1: 100`) | `GET /system/status` + `WS /ws/dashboard` (auth no 1º frame, keepalive) |
| Navegação | "Produtos", "Vendas", "Usuários" (telas inexistentes) | Status, credenciais e link para o dashboard completo em `/` |
| Dependências | React 18.2, Vite 5, axios 1.6 (com `^`), lockfile ignorado | React 19.3.1, Vite 8.4.6, plugin-react 6.4.0, axios 1.23.0, versões exatas + `package-lock.json` |
| CI / Docker | Nenhum | Job `frontend` (npm ci, build, contrato de API) e build multi-stage em `Dockerfile.frontend` servido em `/app/` |
| Diagramas em `docs/` | PR substituía `live_trading_architecture.png` por versão mais antiga | Não integrados (master mantém a versão atual) |

## Pendências

- Teste de browser E2E do painel React atrás do nginx real (planejado para o VPS; o E2E B19.1 cobre o dashboard `web/`).
- O cofre de credenciais só responde em `AUTH_MODE=database`; no modo `env` a tela mostra o 503 com mensagem clara.

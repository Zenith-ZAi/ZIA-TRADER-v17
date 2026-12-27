# ZIA Trader — painel React (integrado a partir do PR #49)

Aplicação React/Vite que consome a API FastAPI real do ZIA-TRADER-v17. Ela é servida em **`/app/`** pelo container `frontend` (Dockerfile.frontend); o dashboard principal continua sendo `web/` em `/`.

## Contratos usados (verificados contra o backend)

| Uso | Endpoint | Notas |
|---|---|---|
| Login | `POST /token` | `application/x-www-form-urlencoded` (`username`, `password`), OAuth2PasswordRequestForm |
| Identidade | `GET /users/me` | `{username, roles}` |
| Status operacional | `GET /system/status` e `WS /ws/dashboard` | `authoritative_operations_status`; WS envia 1º frame `{type:"auth", schema_version:"b14_ws_auth_v1", access_token}` e keepalive a cada 20 s |
| Credenciais de exchange | `/exchange-credentials` (GET/POST/`{id}/validate`/DELETE) | Cofre cifrado; exige `AUTH_MODE=database` (503 em modo `env`) |

Base URL: mesma origem por padrão. Para outra origem, defina `VITE_API_BASE_URL` no build.

## Desenvolvimento

```bash
cd frontend
npm ci
npm run dev     # http://localhost:5173/app/ — proxy para http://127.0.0.1:8000
```

## Build

```bash
npm run build   # gera dist/ (sem sourcemaps)
```

O CI (`frontend` job) executa `npm ci`, `npm run build` e `scripts/ci/react_api_contract_check.py`, que garante que todo caminho de API usado pelo código existe nas rotas FastAPI.

## Segurança

- Token JWT em `sessionStorage` (descartado ao fechar a aba; 401 → volta ao login).
- Segredos de exchange nunca são exibidos de volta; são cifrados no backend.
- Somente provedores suportados pelo backend (Binance). Kraken/Coinbase do PR original foram removidos: não há adaptador nem cofre para eles.
- Live/manual/autonomia permanecem desligados no backend; o painel apenas exibe o estado.

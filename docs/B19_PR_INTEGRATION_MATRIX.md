# B19 — Matriz de Integração de Pull Requests

Auditoria de 2026-12-27 sobre `Zenith-ZAi/ZIA-TRADER-v17`, `master` @ `c47173b`. Nenhum PR foi fechado, mesclado ou comentado. Branch de consolidação: `upgrade/b19-repository-consolidation`.

## 1. Quadro-resumo

| PR | Branch | HEAD | Estado | Base comum | Ahead/Behind master | CI no PR | Mergeável | Decisão B19 |
|---|---|---|---|---|---|---|---|---|
| #49 | `feat/integrar-frontend` | `6895314` | Aberto | `c47173b` (master) | 2 / 0 | **Nenhum** | Sim | **Integrado com correções** |
| #38 | `feature/gate-authoritative-ledger-foundation` | `fd062a5` | Aberto | `360073b` | 3 / 13 | — | — | Não integrado — decisão necessária |
| #36 | `feature/gate-credential-vault` | `f442b96` | Draft | `360073b` | 1 / 13 | — | — | Não integrado — duplicado pelo vault do master |
| #37 | `feature/gate-exchange-gateway` | `252ecb7` | Draft | `360073b` (contém #36) | 3 / 13 | — | — | Não integrado — depende de #36 |
| #35 | `feature/gate-passkey-auth` | `b58b6a3` | Draft | `360073b` | 3 / 13 | — | — | Não integrado — decisão necessária |

Nenhum dos PRs #35–#38 tem execução de CI registrada (nasceram antes do workflow atual). Todos foram feitos em 2026-11-24 a 11-26; o `master` avançou 13 commits depois (B13–B19).

## 2. PR #49 — Integrado

O PR #49 traz um painel React 18 + Vite 5 ("ProjetoZeta", 27 arquivos em `frontend/`) sem CI, Dockerfile, testes ou lockfile, e o título afirma "PRONTO PARA PRODUÇÃO". A auditoria de contrato encontrou incompatibilidades com o backend real:

| Item | PR #49 | Backend real (`api/`) | Ação |
|---|---|---|---|
| Login | `POST /api/token` JSON `{email,password}` | `POST /token` form-urlencoded `username` (OAuth2) | Reescrito |
| Identidade | payload do login | `GET /users/me` → `{username, roles}` | Adicionado |
| Base URL | `/api` fixo no axios | rotas na raiz | `apiConfig.js` (mesma origem ou `VITE_API_BASE_URL`) |
| Token | `localStorage` | — | `sessionStorage` + evento 401 |
| Credenciais | `/exchanges/{binance,coinbase,kraken}/…` (inexistentes) | `/exchange-credentials` (Binance only, `EXCHANGE_CREDENTIAL_PROVIDER`) | `exchangeService.js` reescrito |
| Dashboard | números fixos | `/system/status`, `/dashboard/status`, `WS /ws/dashboard` | Reescrito |
| WebSocket | — | 1º frame `{type:'auth',schema_version:'b14_ws_auth_v1',access_token}`; fecha ocioso em 30 s | Auth frame + keepalive 20 s |
| Navegação | "Produtos/Vendas/Usuários" fictícios | — | Removida |
| Dependências | React 18.2, Vite 5, axios 1.6 com `^`, lock ignorado | — | React 19.3.1, Vite 8.4.6, plugin-react 6.4.0, axios 1.23.0, lock versionado |
| Imagem | — | — | `Dockerfile.frontend` multi-stage (digest fixado), nginx em `/app/` |
| Docs PNG | Substitui `live_trading_architecture.png` por versão antiga | Versão atual | Não integrado |

## 3. PRs #35–#38 — Não integrados (bloqueio: decisão humana)

Todos partem de `360073b`, onde a cabeça do Alembic era `c3f1e2a9b7d4`. Cada um cria uma migration com `down_revision = c3f1e2a9b7d4`:

| PR | Migration | O que entrega | Conflito com o master |
|---|---|---|---|
| #35 passkeys | `migrations/versions/e8c4b70d2a91_passkey_mfa.py` | WebAuthn MFA após senha (`api/routers/passkeys.py`, `security/passkey_service.py`, testes) | Feature inexistente no master (aditiva, sem duplicata). Hoje a cabeça é `b16f4a9c8e21` (4 migrations depois); precisa `down_revision = b16f4a9c8e21` ou merge node. Exige dependência Python de WebAuthn (hoje ausente). |
| #36 vault | `migrations/versions/f72c4a8e1d90_credential_vault_v1.py` | `core/credential_vault.py`, `core/vault_config.py` (KMS envelope) | **Duplicado**: o master tem `security/credential_vault.py`, `envelope_vault.py`, `user_credential_vault.py` (B3/B4, já ligados a `/exchange-credentials`). Integrar criaria dois cofres. |
| #37 gateway | mesma base de #36 + `execution/exchange_gateway.py` | Gateway read-only fail-closed que consome o cofre do #36 | Empilhado no #36; depende do cofre duplicado. O master já tem caminho de credenciais + `Execution Gates`. Redesenho necessário sobre `security/`. |
| #38 ledger | `migrations/versions/d8a11c4e52f0_authoritative_ledger_foundation.py` | Schema-only do ledger autoritativo + testes | Master tem equity ledger (`a5c74e8d2b91`) e ledger de paper trading. Schema novo sobreposto → precisa reconciliação de modelo de dados. |

**Consequência**: mesclar #35–#38 hoje criaria quatro cabeças irmãs no Alembic sobre uma revisão antiga (falha em `alembic upgrade head` multi-head ou ordem indefinida) e duas implementações de cofre. Por isso não foram integrados. Recomendações:

1. **#35 (passkeys)**: reaproveitável — rebase sobre `b16f4a9c8e21`, reescrever migration e adicionar dependência (`py-webauthn` ou `webauthn`). Baixo risco.
2. **#36/#37**: descartar o cofre e redesenhar o gateway sobre `security/credential_vault.py` + `user_credential_vault.py`. Médio risco.
3. **#38**: decidir o modelo autoritativo de ledger (master vs PR) antes de qualquer merge. Alto risco.
4. Ordem sugerida: #38 (modelo) → #36/#37 (gateway) → #35 (passkeys), cada um com PR novo rebaseado e CI verde.

## 4. Commits de origem contabilizados

| Origem | Commits |
|---|---|
| `feat/integrar-frontend` | `29d045b`, `6895314` |
| `feature/gate-authoritative-ledger-foundation` | `9da038c`, `10f9d3a`, `fd062a5` |
| `feature/gate-credential-vault` | `f442b96` |
| `feature/gate-exchange-gateway` | `37bcd62`, `252ecb7` |
| `feature/gate-passkey-auth` | `c83cb1b`, `572c8d9`, `b58b6a3` |

Das 36 branches remotas, 7 estão contidas no `master`; as 29 demais são históricas (PRs já mesclados via squash — #1, #39, entre outros — ou fases antigas B1–B12 reestruturadas), sem PR aberto e sem commits aplicáveis ao core atual. Nenhuma foi alterada, apagada ou reescrita.

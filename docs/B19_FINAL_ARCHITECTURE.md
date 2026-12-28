# B19 — Arquitetura Final (candidata v17.0.0-b19.2-rc)

Estado de referência: branch `upgrade/b19-repository-consolidation` sobre `master` @ `c47173b` (`v17.0.0-b19.1-rc1`). Todas as linhas abaixo existem no código e são exercitadas pela suíte de testes (ver `B19_SANDBOX_VALIDATION_REPORT.md`). Itens marcados **(VPS)** dependem da infraestrutura definitiva e não foram provados no Sandbox.

## 1. Componentes

| Camada | Módulos principais | Estado |
|---|---|---|
| API | `api/main.py`, `api/routers/*` (auth `/token`, `/users/me`, `/system/status`, `/dashboard/status`, `/exchange-credentials`, `/ws/dashboard`, dashboard histórico B16) | Integrada |
| Autenticação | `security/auth*`, modos `env` (Sandbox) e `database` (multi-tenant, RLS) | Integrada; `database` (VPS) |
| Usuários e multi-tenant | tenant/user, escopo RLS por usuário (`test_postgres_client_scope`) | Integrada; RLS real em CI PostgreSQL |
| Cofre de credenciais | `security/credential_vault.py`, `envelope_vault.py`, `user_credential_vault.py` (envelope + AWS KMS), `/exchange-credentials` | Integrada; KMS real (VPS) |
| Dados de mercado | ingestão Binance spot, datasets certificados `data/raw/binance/spot/*.csv.gz` + manifesto SHA-256 | Versionado |
| Modelos | registry (PostgreSQL, concorrência), preflight, candidatos B12 (locais, fora do Git), modelos sintéticos marcados | Integrada |
| IA/orquestração | `ai/`, decisões compra/venda/espera, reação a volatilidade | Integrada |
| Estratégias e validação | `test_b17_3_strategy_validation`, walk-forward sobre dataset certificado | Integrada |
| Execução | Execution Gates (12), OrderManager, broker virtual/paper, Binance Testnet (read-only em testes) | Integrada; live desligado |
| Ledger | equity ledger, ledger paper, consistência (`test_equity_ledger`) | Integrada |
| Segurança operacional | `LIVE=false`, `KILL=true`, autonomia/manual/neural desligados; barra de segurança no painel | Ativo |
| Frontend | React 19 + Vite 8 em `frontend/` servido em `/app/`; painel legado `/` mantido | Integrada |
| CI | GitHub Actions: `lint`, `test` (+PostgreSQL), `secrets` (gitleaks escopado), `frontend`, build de container com smoke `/app/` | Corrigida |
| Deploy | `docker-compose.yml` (imagens configuráveis), nginx TLS, sandbox host-net | Integrada; VPS |

## 2. Fluxo de requisição do painel

```
Browser (/app/) ──login──▶ POST /token (form, username) ──▶ access_token
        │                         └──▶ GET /users/me {username, roles}
        ├──poll 15 s──▶ GET /system/status ─▶ authoritative_operations_status
        │                    {balance, daily_pnl, open_positions, safety{6}, gate_status.gates[12], models, broker}
        └──WS──▶ /ws/dashboard  {auth, b14_ws_auth_v1, access_token} → frames; keepalive 20 s
Credenciais (aba Segurança) ─▶ /exchange-credentials (Binance; testnet|demo|live)
        modo env: 503 database_auth_not_enabled (esperado no Sandbox)
        modo database + KMS: CredentialView (mascarado, versão de chave/segredo)
```

## 3. Decisões de arquitetura mantidas

O cofre é único: `security/` (o `core/credential_vault.py` do PR #36 não entra). O ledger autoritativo continua o do master até decisão sobre o #38. Migrations Alembic: cabeça única `b16f4a9c8e21` (nenhuma migration nova nesta branch). Live trading permanece desabilitado em todos os compose e testes.

## 4. Duplicações verificadas

Não há módulos de core duplicados entre a branch e o `master`; a única integração de código de PR foi o frontend (#49), reescrito sobre os serviços existentes (`api/`), sem copiar backend. `scripts/ci/react_api_contract_check.py` garante no CI que todo caminho chamado pelo frontend existe em rota do FastAPI.

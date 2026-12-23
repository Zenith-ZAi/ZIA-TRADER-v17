# B19.1 — Manifesto do Release Candidate

**Versão proposta**: `v17.0.0-b19.1-rc1` (ainda **não** tagueada) · Data: 2026-12-23 (AST) · Estado: **candidato local, não enviado ao GitHub**

## 1. Identificação

| Campo | Valor |
|---|---|
| Repositório | `https://github.com/Zenith-ZAi/ZIA-TRADER-v17` |
| Commit base (GitHub) | `649a763bd8b4c92953850e6cc34e04c7e94fc566` |
| Conteúdo do candidato | commit base + 377 arquivos (B4–B19.1), conforme `B19_1_GITHUB_SYNC_REPORT.md` |
| Python | 3.12.16 (imagem e venv) |
| Alembic head | `b16f4a9c8e21` (55 tabelas) |
| PostgreSQL / Redis | `postgres:16-alpine`, `redis:7-alpine` (AOF habilitado) |
| nginx | `nginx:1.27-alpine` |

## 2. Imagens Docker (digest SHA-256)

| Imagem | Tag | Digest | Uso |
|---|---|---|---|
| Backend (api + worker) | `zia-trader:b18-sandbox` | `sha256:6c47a75c624b23f1272f0d9e20231e8319f17e6d36426eed25d21ae4eaf50e1f` | **Candidato B19.1** (contém o fix do WS e o Compose novo) |
| Frontend | `zia-trader-frontend:b18-sandbox` | `sha256:a2b1e8759b6af10b76f0177a7d8f5346b486fcfad272a8eff786b2d36c43342a` | Candidato |
| Backend anterior | `zia-trader:b19-candidate` | `sha256:bfa977bec70a217ca53dfd178ff458d8f61fc42d94abbf8df0db94c47d7ac502` | Rollback B19 |
| Frontend anterior | `zia-trader-frontend:b19-candidate` | `sha256:9d519f92c499517a14444feb48b53ecb9968d5437fb3c3e7a14035d793816237` | Rollback B19 |
| Backend B18 | `zia-trader:b18-final` | `sha256:ea8a7eee2ceca27b775aa04ae73dc432b3408fbe3df06f8310d12fbd00847f04` | Rollback B18 |

Build reprodutível: `sudo docker build --network=host -t zia-trader:<tag> .` (backend) e `docker build -f Dockerfile.frontend -t zia-trader-frontend:<tag> .`. O CI publica o digest exportado.

## 3. Dependências (locks com hashes, gerados por `uv pip compile`)

`requirements.lock` (runtime) e `requirements-dev.lock` (dev) com `--generate-hashes`, restritos por `requirements.constraints.txt` (Python 3.12, torch CPU).

| Pacote | Versão | | Pacote | Versão |
|---|---|---|---|---|
| fastapi | 0.168.4 | | sqlalchemy | 2.0.51 |
| starlette | 1.11.2 | | alembic | 1.20.0 |
| uvicorn | 0.58.0 | | psycopg2-binary | 2.9.12 |
| pydantic | 2.14.4 | | redis | 5.0.7 |
| httpx | 0.28.1 | | ccxt | 4.5.98 |
| torch | 2.13.0+cpu | | numpy / pandas | 1.26.4 / 2.2.2 |
| scikit-learn | 1.5.0 | | joblib | 1.6.0 |
| pytest | 9.1.1 | | playwright (dev) | 1.66.1 |

`pip-audit` (2.9.0) nos dois locks em B19: **0 vulnerabilidades** no lock de desenvolvimento; `pip check` limpo. CI repete `uv pip sync`, `pip check` e `pip-audit`.

## 4. Migrações (11 arquivos em `migrations/versions/`)

`8d429f0ec081` initial → `c3f1e2a9b7d4` client_scope → `d4b8f1c7a2e5` credential_ciphertext → `a5c74e8d2b91` equity_ledger_audit_only → `b4d2e4f6a8c0` live_execution_arm (novas no candidato: `4f9a2c7d1b63` provider_identity, `b4f7c2e9a1d8` identity/exchange_credentials, `b5a1c3e5f7d9` position_ledger, `b7d2d043ee8a` order_book_snapshots, `b16f4a9c8e21` candle_datasets). Head exigido em runtime: `REQUIRE_ALEMBIC_HEAD=true`. Compatibilidade validada com backup/restore isolado no CI.

## 5. Configuração (templates sem segredos)

`.env.example`, `.env.vps.example`, `.env.staging.example`, `.env.production.example`. Variáveis obrigatórias para staging: `ENVIRONMENT`, `SECRET_KEY` (gerar no VPS, não versionar), `DATABASE_URL`, `REDIS_URL`, `AUTH_MODE`, `AUTH_USERNAME`/`AUTH_PASSWORD` (modo env) ou credenciais DB (modo database), `BINANCE_MODE=simulated`, `LIVE_TRADING_ENABLED=false`, `LIVE_KILL_SWITCH=true`, `AUTONOMOUS_TRADING_ENABLED=false`, `MANUAL_TRADING_ENABLED=false`, `NEURAL_MODELS_ENABLED=false`, `REQUIRE_PERSISTENT_DATABASE=true`, `REQUIRE_PERSISTENT_REDIS=true`, `REQUIRE_ALEMBIC_HEAD=true`, `API_HOST=127.0.0.1`, `CORS_ALLOWED_ORIGINS` restrito ao domínio de staging.

## 6. Artefatos de modelo

`docs/evidence/b191/model_artifact_manifest.json`: 21 arquivos, 407.5 MB, **não versionados** (`models/` no `.gitignore`). Transformer (`transformer-25609ee80003-s42-20261210T011759337797Z`) e LSTM (`lstm-25609ee80003-s42-20261210T011825968827Z`) têm `production_eligible=false` (dados sintéticos). O runtime é fail-closed: sem artefato válido, `neural_models_ready=false`. Para staging, os artefatos devem ser transferidos separadamente e verificados pelo manifesto (tamanho + SHA-256).

## 7. Conteúdo incluído / excluído

**Incluído**: código (`api/`, `core/`, `ai/`, `execution/`, `security/`, `learning/`, `risk/`, `infra/`, `config/`, `monitoring/`, `web/`, `migrations/`, raiz), testes, scripts, `deploy/` (nginx, Prometheus, alertas), `.github/workflows/ci.yml`, locks, templates de env, `docs/` (83 arquivos de evidência JSON/log + relatórios), `data/replay/b14/*` (212 KB, velas públicas) e `data/manifests/*.json`.

**Excluído**: `models/` (389 MB), `deploy/tls/` e `deploy/secrets/`, `.venv/`, caches (`__pycache__`, `.pytest_cache`), `.env` reais, dumps de banco, `*.log` de execução local, dados brutos de replay fora de `b14`.

## 8. Início (startup) — VPS staging

```bash
git checkout <commit-rc>                     # após autorização e push
cp .env.staging.example .env                 # preencher no VPS (SECRET_KEY novo, senhas)
docker compose -f docker-compose.vps.yml up -d db redis
docker compose -f docker-compose.vps.yml run --rm api alembic upgrade head
docker compose -f docker-compose.vps.yml up -d api worker frontend nginx
curl -fsS https://<staging-host>/readyz      # 200
# Smoke: login, /system/status, WS "WebSocket conectado", ordem manual rejeitada
```

## 9. Rollback

```bash
# Imagem: volta por digest (provado em B19)
docker tag sha256:bfa977be… zia-trader:rollback            # digest B19 anterior (ou b18-final)
APP_IMAGE=zia-trader:rollback FRONTEND_IMAGE=zia-trader-frontend:b19-candidate \
  docker compose -f docker-compose.vps.yml up -d --no-build api worker db-init
# Banco: restaurar dump anterior ao upgrade (pg_dump antes da migração)
# Migrações B4–B16 são aditivas; downgrade só se o restore não for viável: alembic downgrade <rev>
```

## 10. Checklist de segurança

Ver `SECURITY_HARDENING_CHECKLIST.md` (B19) e `B19_1_VPS_READINESS_CHECKLIST.md`. Resumo: live desligado, kill switch ligado, autonomia e ordem manual desligadas, gates fail-closed, JWT HS256 com segredo forte, senhas com hash, cifragem de credenciais, multi-tenant por `client_scope`, nginx com allowlist, API em loopback, TLS 1.2+ root:root 0600, containers non-root/read-only com tmpfs.

## 11. Limitações conhecidas

Modelos sintéticos (não promovidos); modo `env` com JWT stateless sem logout server-side; Sandbox em host-net (bridge real não validado); Testnet/KMS reais não exercitados neste ambiente (sem credenciais no env); testes de estabilidade prolongada e treino pesado deferidos ao VPS.

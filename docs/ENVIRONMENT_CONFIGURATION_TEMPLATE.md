# ZIA-TRADER-v17 — Template de Configuração de Ambiente (B18)

Arquivos no repositório (sem valores reais): `.env.example` (Sandbox/desenvolvimento), `.env.vps.example` (legado, mantido), **`.env.staging.example`** e **`.env.production.example`** (novos na B18). Os arquivos com valores reais ficam fora do Git, em `/etc/zia/<env>.env`, chmod 600, dono root.

## 1. Variáveis obrigatórias (startup falha fechado se ausentes/fracas)

| Variável | Sandbox | Staging | Produção | Regra |
|---|---|---|---|---|
| `ENVIRONMENT` | `development` | `staging` | `production` | Ativa a validação estrita |
| `DOCKER_COMPOSE_PROJECT_NAME` | `zia-trader-sandbox` | `zia-staging` | `zia-production` | Isola redes/volumes |
| `API_HOST_PORT` | (Compose sandbox fixa 8000) | `18080` | `28080` | Obrigatória no VPS; distinta |
| `TLS_DIR` | — | `/etc/zia/staging/tls` | `/etc/zia/production/tls` | Só no nginx |
| `SECRET_KEY` | qualquer (dev) | `openssl rand -hex 32` | idem | ≥32 bytes, sem placeholder |
| `AUTH_USERNAME` / `AUTH_PASSWORD` | — | obrigatórios | obrigatórios | senha ≥16 bytes |
| `METRICS_TOKEN` | vazio (endpoint aberto) | `openssl rand -hex 32` | idem | ≥32 bytes no VPS |
| `METRICS_TOKEN_FILE` | — | `/etc/zia/secrets/metrics_token` | idem | Arquivo 600 montado só no Prometheus |
| `POSTGRES_USER/PASSWORD/DB` | local Compose | próprios | próprios | Nunca iguais entre ambientes |
| `REDIS_PASSWORD` | — | próprio | próprio | `requirepass` |
| `CREDENTIAL_VAULT_BACKEND` | — | `aws-kms` | `aws-kms` | Cofore obrigatório |
| `CREDENTIAL_VAULT_KMS_KEY_ID` / `_KMS_REGION` | — | chave do staging | chave da produção | Chaves distintas |
| `EXCHANGE_CREDENTIAL_SOURCE` | `auto` | `vault` | `vault` | `environment` proibido |

## 2. Flags de segurança (devem permanecer assim no Compose VPS)

```text
AUTO_START_ENGINES=false
DEMO_AUTH_ENABLED=false
LIVE_TRADING_ENABLED=false
LIVE_MODE=false
LIVE_KILL_SWITCH=true
SHADOW_MODE_ENABLED=true
AUTONOMOUS_TRADING_ENABLED=false
MANUAL_TRADING_ENABLED=false
NEURAL_MODELS_ENABLED=false
BACKTEST_USE_ENSEMBLE=false
BINANCE_MODE=simulated          # live/mainnet proibidos pelo startup
BINANCE_API_KEY=""              # credenciais vêm do cofre por usuário
BINANCE_SECRET_KEY=""
REQUIRE_PERSISTENT_DATABASE=true
REQUIRE_PERSISTENT_REDIS=true
REQUIRE_ALEMBIC_HEAD=true
RATE_LIMIT_BACKEND=redis
RATE_LIMIT_TRUST_PROXY=true
REQUIRE_TLS_PROXY=true
CORS_ALLOW_CREDENTIALS=false
CORS_ALLOWED_ORIGINS=https://<dominio-do-ambiente>
OTEL_ENABLED=false              # opt-in; nunca herdar OTEL_* do host
WORKER_IDLE_SECONDS=60
WORKER_HEARTBEAT_PATH=/app/data/zia_worker_heartbeat.json
DECISION_LOCK_TTL_SECONDS=30
DECISION_LOCK_RENEW_SECONDS=10
HTTP_CONNECT_TIMEOUT_SECONDS=5
HTTP_READ_TIMEOUT_SECONDS=15
HTTP_MAX_RETRIES=2              # retry limitado
```

## 3. Parâmetros de performance/infra (ajustar no VPS após medição)

`DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=10`, `DB_POOL_TIMEOUT_SECONDS=30`, `DB_POOL_RECYCLE_SECONDS=1800`, `HTTP_MAX_CONNECTIONS=50`, `HTTP_MAX_KEEPALIVE_CONNECTIONS=20`, `HTTP_PROVIDER_CONCURRENCY=10`, `PROVIDER_FAILURE_THRESHOLD=3`, `PROVIDER_CIRCUIT_COOLDOWN_SECONDS=60`, `FEED_STALENESS_MULTIPLIER=3.0`, `API_RATE_LIMIT_INTERVAL=60`, `API_RATE_LIMIT_BY_IP=100`, `API_RATE_LIMIT_BY_USER=100`, `PROMETHEUS_RETENTION=15d`.

## 4. Evidência de validação

- `docker compose --env-file <vazio> -f docker-compose.vps.yml config` falha sem as variáveis `:?` (nome do projeto, `ENVIRONMENT`, `AUTH_*`, `SECRET_KEY`, `POSTGRES_*`, `REDIS_PASSWORD`, `TLS_DIR`, `API_HOST_PORT`, `METRICS_TOKEN`). Logs: `docs/evidence/b18/compose_*_config.log` (com valores fictícios e sem impressão dos mesmos).
- Startup `test_startup_validation.py` (45+ casos) e `tests/test_b18_infrastructure_security.py` cobrem: `SECRET_KEY`/`METRICS_TOKEN` curtos ou placeholder, CORS wildcard, cofre ausente, Redis não persistente, DB não PostgreSQL, flags ativas e `BINANCE_MODE=live`.
- Smoke real: container read-only com `DATABASE_URL`/`REDIS_URL` locais retornou `/readyz` 200 com `database.persistent=true` e `redis.persistent=true`.

## 5. Geração de valores (exemplo; o operador executa, nada é gerado automaticamente pelo agente)

```bash
openssl rand -hex 32 > /etc/zia/secrets/metrics_token && chmod 600 /etc/zia/secrets/metrics_token
install -m 600 -o root -g root .env.staging.example /etc/zia/staging.env   # depois preencher
```

Nunca commitar os arquivos preenchidos. Nunca reutilizar `SECRET_KEY`, `AUTH_PASSWORD`, `METRICS_TOKEN` ou chaves de exchange entre staging e produção.

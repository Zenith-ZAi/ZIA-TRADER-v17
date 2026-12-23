# ZIA-TRADER-v17 — B18: Relatório de Infraestrutura e Segurança

Data: 2026-12-22 (UTC). Base Git: `649a763bd8b4c92953850e6cc34e04c7e94fc566`, árvore de trabalho sem commit, sem push e sem deploy. Ambiente: Sandbox Linux arm64, Docker 29.1.3, Python 3.12, PostgreSQL 16 local e Redis 7 local (db15 de teste).

## 1. Escopo e princípio

A B18 tratou apenas infraestrutura, segurança, resiliência operacional e preparação para staging VPS. Nenhum modelo, estratégia, peso, Gate de risco, lógica do OrderManager, broker ou Ledger teve regra de negociação alterada. As mudanças na negociação foram somente de observação: um decorador não intrusivo em `submit`, `submit_exit`, `confirm` e `cancel` do `OrderManager` conta o ciclo de vida das ordens em métricas de cardinalidade limitada. Se a métrica falhar, a exceção é engolida e o resultado original é devolvido.

Produção continua desativada. O startup em `staging`/`production` exige `LIVE_TRADING_ENABLED`, `LIVE_MODE`, `AUTONOMOUS_TRADING_ENABLED`, `MANUAL_TRADING_ENABLED`, `NEURAL_MODELS_ENABLED` e `AUTO_START_ENGINES` em `false`, `LIVE_KILL_SWITCH=true`, `SHADOW_MODE_ENABLED=true`, e proíbe `BINANCE_MODE` `live`/`mainnet` (validação já existente da B17, preservada e ampliada).

## 2. B18.1 — Auditoria de infraestrutura

A auditoria leu o repositório antes de qualquer alteração. Os problemas encontrados e corrigidos:

| Achado | Evidência | Correção |
|---|---|---|
| 86 vulnerabilidades em 14 pacotes no lock anterior | `docs/evidence/b18/dependency_audit_before.json` (pip-audit 2.9.0) | Lock recompilado com hashes; depois, 0 achados (`dependency_audit_after.json`) |
| `python-jose` → `ecdsa` e `orjson` vulneráveis no runtime | `legacy_imports.txt`, auditoria anterior | Removidos; JWT migrado para PyJWT 2.15.1 (HS256 exclusivo) |
| `ccxt` transitivamente puxava `orjson` | auditoria | ccxt 4.5.75 → 4.5.98 |
| FastAPI/Starlette/uvicorn antigos com advisories | auditoria | FastAPI 0.168.4, Starlette 1.11.2, uvicorn 0.58.0, OpenTelemetry 1.46.2/0.67b2 |
| `requirements.lock` era um snapshot (header de compile com conteúdo de freeze), inválido para `uv pip sync` | inspeção | Recompilado com `uv pip compile --universal --torch-backend cpu --generate-hashes`; `requirements.constraints.txt` regenerado da resolução auditada |
| Ferramentas de desenvolvimento misturadas no runtime | requirements | `requirements-dev.txt`/`requirements-dev.lock` separados (Playwright 1.66.1) |
| Telemetria herdava `OTEL_*` do host do Sandbox e exportava para um coletor externo | tráfego observado no primeiro teste focado | `OTEL_ENABLED=false` por padrão (opt-in), Compose fixa `OTEL_ENABLED` |
| Compose publicava portas de DB/Redis e não tinha healthchecks, cap_drop, read_only nem redes internas | `docker-compose.yml`/`docker-compose.vps.yml` anteriores (cópia em `docker-compose.vps.before.yml`) | Compose reescritos (seção 3) |
| `/metrics` público e sem autenticação | teste de container real: `GET /metrics -> 200` | `METRICS_TOKEN` obrigatório (≥32 bytes) em staging/produção; scrape Prometheus com bearer |
| Frontend era servido por nginx com entrypoint root | Dockerfile.frontend anterior | `Dockerfile.frontend` nonroot, sem Node/bundler (frontend é estático) |
| Porta local da API igual nos dois ambientes | `docker compose config` | `API_HOST_PORT` obrigatório e distinto por ambiente |

Dependências de IA (torch, pandas, numpy, scikit-learn, xgboost) foram preservadas nas mesmas versões resolvidas; `uv pip check` retorna "No broken requirements found".

## 3. B18.2 — Containerização

- `Dockerfile`: bases por digest multiarquitetura (python:3.12-slim `d348349087e7…0c14`, uv 0.12.19 `04d046b13e60…f424`), `apt-get upgrade`, `uv pip sync --torch-backend cpu` com lock hasheado, `uv pip check`, remoção de `uv` e `pip` da imagem final, usuário `nonroot:nonroot`, OCI labels e `HEALTHCHECK` em `/livez`.
- `Dockerfile.frontend`: nginx 1.27-alpine (`65645c7bb6a0…2a10`) por digest, nonroot, sem entrypoint root, configuração própria em `deploy/frontend-nginx-main.conf`.
- `docker-compose.yml` (Sandbox) e `docker-compose.vps.yml` (staging/produção): anchors para backend, worker, frontend, proxy, DB e Redis; redes `backend` e `edge` internas; DB e Redis **sem `ports`**; `cap_drop: ALL` em todos os serviços; `no-new-privileges`; `read_only` com `tmpfs /tmp` nos serviços de aplicação; healthchecks para api, worker, db, redis e frontend; imagens por digest.
- DB (`postgres:16-alpine@sha256:e7642ac3e515…2c93`) recebe apenas as capacidades de que o entrypoint oficial precisa para `chown`/`gosu` (CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID). Isso foi decidido por análise da imagem; o runtime do Compose não pôde ser validado no Sandbox (bloqueio descrito na seção 9).
- Worker com `WORKER_IDLE_SECONDS` (60 no Compose, default 0 mantém o comportamento one-shot existente) publica heartbeat atômico, sem iniciar engines e sem dados de conta/exchange.

Evidência: `docs/evidence/b18/compose_structure_redacted.json` (projetos, portas, cap_drop, usuários, redes, chaves de env — sem valores), `compose_{sandbox,staging,production}_config.log`, `build_backend_final.log`, `frontend_build.log`, `container_runtime_smoke.log`.

## 4. B18.3 — Segredos

- Credenciais de exchange em staging/produção exigem `CREDENTIAL_VAULT_BACKEND=aws-kms` e `EXCHANGE_CREDENTIAL_SOURCE=vault`; `EXCHANGE_CREDENTIAL_SOURCE=environment` é proibido. O cofre sem chave KMS retorna `UnavailableExchangeCredentialVault` e **não** faz fallback para plaintext.
- Compose VPS deixa `BINANCE_API_KEY`, `BINANCE_SECRET_KEY` e `BINANCE_DEMO_*` vazios; as chaves vêm do cofre por usuário, preservando a propriedade única de cada usuário (B4).
- Logs passam por `sanitize_log_value`: redação recursiva por chave (`password`, `secret`, `token`, `api_key`, `authorization`, `cookie`, `private_key`, `credential`), exceto metadados como `exchange_credential_id`; redação por padrão de Bearer, JWT, chaves AWS `AKIA/ASIA` e `apiKey=/signature=/password=`.
- `.gitignore` bloqueia `.env*` (exceto os exemplos), `deploy/secrets/*` e chaves `.pem`. O CI tem um job `secrets` com gitleaks 8.30.1 pinado e verificado por checksum.
- `RESTORE_CONFIRM_DATABASE`/`RESTORE_OPERATOR_APPROVED` e as credenciais do restore vão por variáveis de ambiente, nunca por argumento de linha de comando.

Pendências explícitas: a retirada de permissões de saque nas credenciais de Testnet **não** foi comprovada, porque isso só se verifica na Binance com as chaves reais. Deve ser conferido no painel da Binance antes de qualquer uso operacional. Não foram geradas credenciais novas.

## 5. B18.4 — Segurança da aplicação

- JWT: PyJWT com `alg=HS256` fixo, `exp` e `iat` obrigatórios, `iat` no futuro rejeitado, assinatura verificada, `alg=none` e algoritmos assimétricos recusados. Testes em `tests/test_b18_infrastructure_security.py`.
- Startup falha fechado com: CORS contendo `*`, CORS com credentials, `ALGORITHM != HS256`, `SECRET_KEY`/`AUTH_PASSWORD`/`METRICS_TOKEN` curtos ou placeholder, cofre diferente de aws-kms, origem de credencial diferente de vault, Redis não persistente, DB não PostgreSQL, alembic head ausente e `TENANT_MODE != single` (isolamento multi-tenant segue como bloqueio da B8: uma implantação por tenant).
- Rate limit distribuído por Redis continua obrigatório em staging/produção (B4), com `RATE_LIMIT_TRUST_PROXY=true` atrás do nginx.
- WebSocket autentica por header ou mensagem efêmera e rejeita token em query string por padrão (testes B4 preservados).
- Scan de dependências: lock runtime com 0 vulnerabilidades; pacotes instalados **dentro da imagem final** também com 0 vulnerabilidades (`image_dependency_audit.json`). O `pip` herdado da base (25.0.1, 6 advisories) foi removido da imagem.

## 6. B18.5 — Banco de dados e persistência

- Restore reescrito em `scripts/db_restore.sh`: checksum obrigatório (`.sha256` ou `SHA256SUMS`), falha se o checksum não bate, destino precisa estar vazio (nenhuma tabela pública), origem = destino é bloqueada, destino remoto exige `RESTORE_OPERATOR_APPROVED=true` e `RESTORE_CONFIRM_DATABASE` exato, sem `--clean`/`--if-exists` e `--exit-on-error`, com credenciais via env.
- Teste real isolado `tests/test_b18_restore_integration.py`: copiou `zia_test` como template para um banco descartável, fez backup com `db_backup.sh` (diretório 0700 + `.sha256`), restaurou em banco vazio e comparou **55 tabelas / 1564 linhas** por contagem + md5 de conteúdo ordenado. Resultado idêntico. `alembic_version=b16f4a9c8e21`. Recusou destino não vazio sem alterar dados e destino remoto sem aprovação, sem vazar senha. Bancos temporários removidos ao final; `zia_test` não foi tocado. Evidência: `restore_integration_evidence.json`, `restore_integration.log`.
- Redis no VPS: `requirepass`, AOF `everysec`, healthcheck autenticado via `REDISCLI_AUTH`, apenas na rede `backend`. Db0 para cache, db1 para rate limit.

## 7. B18.6 — Observabilidade

- `/livez`: somente processo, sem IO. `/readyz` e `/healthz`: checagem real de DB e Redis (com `required_persistent=True`, falha fechada com 503 em vez de cair para memória).
- Métricas novas `zia_b18_*`: requests HTTP (rota normalizada, sem query/token), latência HTTP, conexão de exchange, idade dos dados de mercado, latência de inferência, heartbeat/health/restart do worker, ciclo de vida de ordens e rejeições de Gate (labels limitados: `unauthorized`, `stale`, `unavailable`, `missing_credentials`, `invalid`, `duplicate`, `circuit_breaker`, `other`, `none`). Reconciliação já tinha `reconciliation_divergence_total` (B11).
- Logs JSON com `correlation_id` validado (alfanumérico `_-`, até 64 caracteres; caso contrário UUID) e redação (seção 4).
- Alertas (`deploy/alert_rules.yml`, 9 regras): latência de decisão, erro de provedor, divergência de reconciliação, kill switch, drawdown, heartbeat do worker, exchange desconectada, dados stale e readiness.

## 8. B18.7 — Resiliência leve

Reexecutados harnesses existentes (sem estresse pesado e sem ordens reais): `test_b5_resilience`, `test_e2e_resilience`, `test_phase5_broker_resilience`, `test_b13_execution_logic`, `test_b14_integration`, `test_b5_position_ledger`, `test_equity_ledger`, `test_model_validation`: **73 passed, 1 skipped** (`resilience_light.log`). Eles cobrem timeout/desconexão/reconexão de exchange e WS, duplicidade de ordens, dados stale, credenciais ausentes, modelo inválido, inconsistência de Ledger e reconciliação, todos com comportamento fail-closed e sem loops ilimitados.

Testes novos B18: worker idle sem engines, Redis persistente obrigatório, JWT endurecido, redação, liveness sem IO, Compose (sem portas de DB/Redis, digests, redes internas, cap_drop, staging≠produção), checksum ausente/adulterado, restore (skip sem PostgreSQL), telemetria opt-in e métricas de ciclo de vida.

## 9. B18.8/B18.9 — Preparação VPS e auditoria final

Entregues: `VPS_DEPLOYMENT_RUNBOOK.md`, `SECURITY_HARDENING_CHECKLIST.md`, `ENVIRONMENT_CONFIGURATION_TEMPLATE.md`, `DISASTER_RECOVERY_PLAN.md` e este relatório. O CI foi endurecido: actions pinadas por commit SHA, `permissions: contents: read`, `persist-credentials: false`, gitleaks, audit do lock runtime e dev, Compose config, build backend/frontend e scan dos pacotes instalados na imagem. Nenhum deploy automático.

## 10. Resultados de execução (evidência)

| Execução | Resultado | Arquivo |
|---|---|---|
| Regressão focada B18 (infra, segurança, API, identidade, VPS, factory, WS, flags, restore real) | 144 passed, 0 failed | `focused_regression.log` |
| Resiliência leve | 73 passed, 1 skipped | `resilience_light.log` |
| Restore PostgreSQL isolado real | 2 passed | `restore_integration.log` |
| Regressão completa (mesmo critério B17, com PostgreSQL e Redis locais) | 925 passed, 0 failed, 8 skipped, 1 deselected, 170,44 s | `full_suite_final.log`, `skipped_tests.txt` |
| PostgreSQL isolado excluído da suíte (B16, `tests/test_b16_frontend_history.py`) | 1 passed | `pg_isolated.log` |
| pip-audit lock runtime / imagem | 0 / 0 vulnerabilidades | `dependency_audit_after.json`, `image_dependency_audit.json` |
| Build backend | exit 0, `sha256:ea8a7eee2cec…7f04`, nonroot | `build_backend_final.log` |
| Build frontend | exit 0 | `frontend_build.log` |
| `docker compose config` sandbox/staging/produção | exit 0 nos três | `compose_*_config.log` |
| Container API real (`--network host`, read-only, cap_drop ALL) | `/livez` 200, `/readyz` 200 com PostgreSQL+Redis reais, `/order` sem auth 401, uid 999 | `container_runtime_smoke.log` |

## 11. Limitações e blockers explícitos

1. **Docker Compose `up` não executado no Sandbox.** O daemon falha ao criar rede bridge (`iptables raw/DIRECT ACCESS FILTERING`). Por isso o smoke usou `docker run --network host` com as mesmas flags de hardening, e o Compose foi validado só com `config`. A topologia completa (redes internas, nginx, frontend, DB/Redis containers) precisa ser validada no VPS staging.
2. **Capacidades do container DB** com `cap_drop ALL` + capacidades mínimas foram decididas por análise da imagem, não por runtime real no Compose. Validar no staging.
3. **Credenciais Binance Testnet/AWS KMS reais**: 8 testes opt-in continuam `skipped` (`test_b4_real_integrations.py` ×5, `test_b4_user_data_stream.py` ×1, `test_aws_kms_integration.py` ×2; exigem `ZIA_AWS_KMS_KEY_ID`/`BINANCE_TESTNET_KEY` injetados — nenhuma chamada real é feita sem eles, por decisão dos próprios testes). Lista completa em `skipped_tests.txt`. Permissão de saque desativada não comprovada (seção 4).
4. **Sem VPS**: hardening Linux/firewall/TLS, watchdog e estabilidade contínua ficam para o VPS. Nada aqui declara prontidão de produção.
5. **Isolamento multi-tenant** não implementado (bloqueio B8): uma implantação por tenant.
6. `alembic upgrade head` não foi executado contra o PostgreSQL do Compose; migrations foram validadas pela suíte existente e pelo restore (seção 6).

## 12. Recomendação

Recomendo uma fase final de engenharia (B19) antes do staging VPS, com: testes de integração do Compose completo no staging (redes internas, proxy TLS, frontend, DB/Redis como containers), verificação das capacidades do DB, prova de permissões sem saque nas credenciais de Testnet, runbook de rollback de imagem por digest testado e revisão dos advisories das dependências de desenvolvimento (Playwright). A produção com dinheiro real permanece fora de escopo e bloqueada.

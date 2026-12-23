# Runbook de preparação e migração para VPS

**Projeto:** ZIA-TRADER-v17
**Objetivo:** executar um mês de backtesting multiativo com banco persistente, alimentar observações de aprendizado e operar inicialmente somente em histórico, shadow, paper, Demo ou Testnet.
**Regra principal:** este runbook não habilita mainnet nem trading com capital real.

## 1. Arquitetura recomendada

O VPS deve executar o projeto em Docker Compose com quatro camadas isoladas. PostgreSQL guarda o estado operacional, intents, reconciliação, proteções, observações e registros de backtest. Redis fornece estado/cache persistente com AOF e senha. A API fica separada do worker e exposta inicialmente apenas em `127.0.0.1`; um proxy reverso com TLS pode ser adicionado depois. Os jobs de coleta, backtesting e notícias são one-shot e entram pelo perfil `jobs`, não pelo loop principal.

| Serviço | Função | Exposição | Persistência |
|---|---|---|---|
| `db` | PostgreSQL 16 para estado e auditoria | somente rede interna | volume `postgres_data` |
| `redis` | cache/estado com AOF | somente rede interna | volume `redis_data` |
| `api` | FastAPI, health, métricas e controle | localhost inicialmente | `app_data`, `app_models`, `app_logs` |
| `worker` | análise contínua e reconciliação | nenhuma | mesmos volumes de aplicação |
| `monthly-backtest` | coleta pública e backtest histórico | job one-shot | datasets e resultados em `app_data` |
| `news-ingest` | ingestão opcional de notícias/tendências | job one-shot | artigos e snapshots no PostgreSQL |

A rede externa necessária para o primeiro mês é somente leitura: OHLCV público e, caso o operador configure chaves próprias, provedores de notícias. Nenhuma chave de trading é necessária para o backtesting. O endpoint de saúde da API não deve ser publicado diretamente na Internet sem TLS, autenticação adequada e controles no proxy.

## 2. Fases de operação

| Fase | Configuração | O que medir | Critério de passagem |
|---|---|---|---|
| Sandbox | `BINANCE_MODE=simulated`, `SHADOW_MODE_ENABLED=true`, todas as flags live false | testes, integridade, latência local, reconciliação fake | suíte verde e preflight aprovado |
| Histórico no VPS | banco PostgreSQL, Redis persistente, `monthly-backtest` para 31 dias e múltiplos ativos | PnL, drawdown, trades, taxas, slippage/fricção, cobertura, gaps de candles, hash do dataset | relatório reproduzível; nenhuma promoção automática |
| Shadow/paper | worker ativo sem envio ou com simulador; notícias e tendências opcionais | divergência entre sinal, modelo, risco e execução simulada; saúde Redis/DB; reinícios | período prolongado sem perda de estado e sem ordens inesperadas |
| Demo/Testnet | `BINANCE_MODE=demo` ou `testnet`, apenas chaves dedicadas de sandbox | fills, rejeições, rate limits, OCO, reconciliação e kill switch | testes manuais e automatizados de incidente aprovados |
| Capital real | fora deste escopo | auditoria independente, permissões mínimas, capital e limites aprovados | somente após aprovação humana explícita e mudança controlada de configuração |

O aprendizado deve ser **observacional e controlado**. O replay histórico pode criar observações causais e rótulos somente quando houver candles futuros suficientes. Um modelo candidato deve permanecer separado de `models/production` até que suas métricas OOS, estabilidade por ativo/regime, custos, drawdown e qualidade dos dados sejam revisados. O resultado de um mês não prova robustez para outro regime de mercado.

## 3. Preparação do servidor

No VPS, instale Docker Engine e o plugin Compose por procedimento oficial do provedor escolhido. Crie um usuário de deploy sem uso cotidiano de root, habilite SSH por chave, desabilite login root e senha, aplique atualizações do sistema e configure firewall. Libere somente SSH a partir de faixa confiável e HTTP/HTTPS no proxy reverso; **não libere publicamente as portas 8000, 5432 ou 6379**.

Clone a branch publicada e crie o ambiente privado:

```bash
git clone https://github.com/Zenith-ZAi/ZIA-TRADER-v17.git
cd ZIA-TRADER-v17
cp .env.vps.example .env.vps
chmod 600 .env.vps
```

Gere valores privados fora do Git, por exemplo com `openssl rand -hex 32`, e substitua `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `AUTH_PASSWORD` e `SECRET_KEY`. Não reutilize credenciais que tenham sido expostas em arquivos antigos. Chaves de Binance, se necessárias para Demo/Testnet, devem ser criadas com permissões mínimas e sem saque; para o primeiro backtest, deixe-as vazias.

## 4. Subida inicial e preflight

Suba primeiro somente os serviços de persistência e valide o schema e os volumes:

```bash
docker compose --env-file .env.vps -f docker-compose.vps.yml up -d db redis
docker compose --env-file .env.vps -f docker-compose.vps.yml run --rm db-init
docker compose --env-file .env.vps -f docker-compose.vps.yml run --rm --no-deps api python scripts/vps_preflight.py --strict
docker compose --env-file .env.vps -f docker-compose.vps.yml up -d api worker
curl --fail http://127.0.0.1:8000/healthz
```

O serviço `db-init` executa `alembic upgrade head`; API e worker só são iniciados depois de sua conclusão. O preflight, com `REQUIRE_ALEMBIC_HEAD=true`, verifica a revisão atual contra o head versionado e **não cria schema** durante a checagem. Também bloqueia flags live/autonomia/manual ativas, PostgreSQL/Redis indisponíveis, tabelas mínimas ausentes, persistência não confirmada ou diretórios não graváveis. O caminho PostgreSQL de `DatabaseManager.create_tables()` também delega ao Alembic e serializa upgrades com advisory lock; SQLite/create_all permanece restrito a desenvolvimento/testes locais.

Mantenha `REQUIRE_TLS_PROXY=false` durante o bootstrap inicial. Para habilitar a verificação, substitua `TLS_PREFLIGHT_URL` por um domínio coberto pelo `fullchain.pem` e mantenha esse hostname como SNI/identidade do certificado. Compose encaminha `REQUIRE_TLS_PROXY`, `TLS_PREFLIGHT_URL` e `TLS_PREFLIGHT_CONNECT_HOST` ao container API; o target `nginx` direciona somente o TCP à porta 443 na rede interna Compose, enquanto a API **não** monta a chave privada. Como o proxy depende da API saudável, suba primeiro API/worker com todas as flags de trading desligadas, inicie `nginx` com `--profile proxy`, altere `REQUIRE_TLS_PROXY=true` no `.env.vps` e então execute novamente o preflight estrito. O handshake validado confirma cadeia, hostname/SNI e que o Nginx está servindo TLS; se o domínio/certificado estiver ausente, o preflight bloqueia.

## 5. Backtesting de um mês

Execute o job one-shot com o perfil `jobs`. O comando baixa candles fechados do endpoint público, pagina em lotes, remove duplicatas, calcula SHA-256, aplica fricção configurada, executa o backtest sem olhar o futuro e grava cada resultado na tabela `backtest_runs`:

```bash
docker compose --env-file .env.vps -f docker-compose.vps.yml --profile jobs run --rm monthly-backtest
```

Para uma janela reprodutível, use datas UTC explícitas no runner:

```bash
docker compose --env-file .env.vps -f docker-compose.vps.yml --profile jobs run --rm monthly-backtest \
  python -m scripts.run_monthly_backtest \
  --symbols BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT \
  --interval 1h --days 31 \
  --start-date 2026-07-01T00:00:00Z \
  --end-date 2026-08-01T00:00:00Z \
  --data-dir /app/data/monthly_backtest \
  --output /app/data/monthly_backtest_result.json
```

A janela acima é apenas um exemplo de forma de execução; datas e ativos devem ser definidos pelo operador conforme o objetivo do experimento. Registre o intervalo, timezone, dataset, hash, versão do commit, configuração de fricção, taxas, quantidade de operações, drawdown e falhas de coleta. OHLCV não contém histórico completo de bid/ask, profundidade, latência ou slippage realizado; portanto essas dimensões devem ser marcadas como não observadas ou aproximadas por fricção explícita, nunca inventadas.

## 6. Aprendizado e replay

Após o backtest, o replay causal pode gerar observações históricas no PostgreSQL:

```bash
docker compose --env-file .env.vps -f docker-compose.vps.yml run --rm --no-deps api \
  python scripts/run_learning_replay.py \
  --symbol BTC/USDT --interval 1h --limit 744
```

O serviço `api` já recebe `DATABASE_URL` pelo Compose; não coloque senhas na linha de comando em um shell compartilhado. O exemplo serve para explicar o fluxo; em operação use a variável de ambiente já injetada no serviço e uma conta PostgreSQL com menor privilégio. O treinamento OOS deve apontar para uma cópia versionada do CSV, salvar o candidato em diretório separado e exigir revisão humana antes de alterar `ENSEMBLE_MODEL_DIR`:

```bash
docker compose --env-file .env.vps -f docker-compose.vps.yml run --rm --no-deps api \
  python -m learning.training_pipeline /app/data/monthly_backtest/btcusdt_1h.csv \
  --model-dir /app/models/candidates/$(date -u +%Y%m%dT%H%M%SZ)
```

O resultado de teste negativo ou instável deve permanecer como evidência de validação, sem promoção. Não se deve treinar ou ativar Transformer/LSTM automaticamente no loop do worker.

## 7. Notícias e fontes auxiliares

A ingestão de notícias/tendências é opcional e deve ser executada como job separado, com limites, cache, timeout, health dos provedores e persistência do horário de coleta. Chaves devem ser fornecidas somente por `.env.vps` ou secret manager. Falha de provedor não deve ser convertida em sentimento neutro quando a política de entrada exige fail-closed; a saúde da fonte precisa aparecer no relatório.

```bash
docker compose --env-file .env.vps -f docker-compose.vps.yml --profile jobs run --rm news-ingest
```

## 8. Backup, restauração e observabilidade

Execute backup periódico com permissões restritas:

```bash
chmod +x scripts/vps_backup.sh
COMPOSE_FILE=docker-compose.vps.yml ENV_FILE=.env.vps BACKUP_ROOT=/srv/zia-backups ./scripts/vps_backup.sh
```

O script salva `pg_dump`, espera o `BGSAVE` do Redis terminar e copia `/data/dump.rdb`, além de dados e modelos montados. `timeout` limita cada chamada Docker; os defaults são 600 segundos para operações de backup e 75 segundos para o comando completo do snapshot Redis. O polling Redis tem 60 consultas de 1 segundo e falha se `INFO` estiver inválido, o contador não avançar ou o último save falhar; esses limites podem ser ajustados por variáveis do script. O `SHA256SUMS` cobre os arquivos copiados e o `MANIFEST` os inventaria. O script não copia `.env` nem segredos. O snapshot Redis é um ponto no tempo; não substitui teste de restauração nem garante consistência transacional entre Redis e PostgreSQL. Restaure em outro projeto/volume isolado e valide contagem de tabelas, intents, backtests, observações, arquivos, estado Redis e checksums antes de confiar no backup.

Colete logs da API e do worker, `/healthz`, `/status` autenticado e `/metrics` atrás de uma camada de acesso controlado. Crie alertas para processo reiniciando, Redis em fallback de memória, banco indisponível, reconciliação em `attention`/`error`, crescimento anormal de intents pendentes, perda de dados e ativação de kill switch. Não envie tokens, URLs com senha ou payloads de credenciais para logs.

## 9. Critérios antes de qualquer saldo controlado

Antes de qualquer operação com saldo, mantenha pelo menos: um ciclo histórico reprodutível; um período de shadow/paper sem perda de estado; teste de reinício de API, worker, PostgreSQL e Redis; reconciliação após queda de rede; duplicidade de `clientOrderId`; proteção OCO/fallback; cancelamento pelo kill switch; limites de perda diária/semanal/mensal; testes de rate limit; backup e restauração; e revisão dos logs por uma pessoa responsável.

Mesmo depois desses critérios, o saldo deve ser mínimo, as chaves devem negar saque, as permissões devem ser limitadas ao produto necessário, a autonomia deve continuar desligada até aprovação explícita e o operador deve conseguir interromper todos os processos. Perder e ganhar em um mês de dados faz parte da medição do sistema; não é prova de que o algoritmo aprendeu uma regra transferível ao mercado ao vivo.

## 10. Alternativas de hospedagem

| Abordagem | Tradeoffs | Custo | Complexidade |
|---|---|---:|---:|
| VPS Docker solicitado | Controle de sistema, volumes, cron, firewall e recursos acima do Sandbox; exige hardening, backup, TLS e manutenção do operador. | Conforme provedor e tamanho escolhido | Média/alta |
| Hospedagem gerenciada persistente | Menos manutenção de SO e TLS; limites de CPU/RAM, customização e execução de componentes pesados podem impedir o backtest mensal e o stack Docker atual. | Conforme plano/uso | Baixa/média |
| Máquina local sempre ligada | Sem novo custo de servidor e adequada para dados sensíveis; depende de energia, rede, IP, disponibilidade e não é um ambiente independente. | Custo marginal de operação | Média |

Para o workload descrito, o VPS é uma escolha coerente porque o projeto já usa Docker, Python científico, PostgreSQL/Redis, jobs e volumes persistentes. A recomendação é começar com recursos moderados e medir CPU, RAM, I/O, tempo de coleta e duração do backtest antes de aumentar o plano; não é necessário GPU para o fluxo Ensemble/OOS descrito.

## 11. Validação pré-VPS (atualizada em 2026-10-21)

Nesta rodada, `docker`/Compose/Podman não estavam instalados no Sandbox. Os dois arquivos Compose passaram por leitura YAML estática e por asserts de contrato: `db-init` usa `alembic upgrade head`, flags live/autostart permanecem false, API está vinculada a loopback e API/worker usam filesystem somente leitura e `cap_drop`. Isso não é equivalente a `docker compose config`, build ou smoke real; a execução no VPS/runner Docker continua obrigatória. Consulte `docs/INFRASTRUCTURE_AUDIT.md`.

A suíte local desta revisão terminou com **189 passed, 3 skipped, 1 warning**; `compileall` e `git diff --check` passaram. `uv pip check` terminou com exit 1 por incompatibilidade de plataforma em `nvidia-cusparselt-cu13`. Um experimento histórico de backtest de 31 dias BTCUSDT/1h, 743 barras, persistido em SQLite temporário e com zero trades continua registrado como fluxo técnico de uma rodada anterior; ele não é dataset de procedência validada, evidência OOS nem indicação de retorno. Nenhum treino, promoção de modelo, conexão a exchange, deploy VPS ou ordem real foi executado nesta avaliação.

---

# Atualização B18 — Runbook de staging/produção controlada (2026-12-22)

Status: preparação concluída na B18. Nada foi provisionado, instalado ou implantado. Cada etapa exige autorização explícita do responsável do projeto. O texto acima é preservado como histórico das fases B9–B10/B17; onde ele diverge deste bloco (ex.: `REQUIRE_TLS_PROXY=false` no bootstrap, `--profile proxy`), vale o bloco B18.

## B18.1 Especificação mínima da VPS

| Item | Staging | Produção |
|---|---|---|
| CPU | 4 vCPU (arm64 ou x86_64) | 8 vCPU |
| RAM | 8 GB | 16 GB |
| Disco | 80 GB SSD cifrado | 160 GB SSD cifrado |
| SO | Ubuntu 24.04 LTS atualizado | idem |
| Docker | Engine ≥ 27 + Compose v2 (validado no Sandbox com 29.1.3) | idem |
| Exposição | pública só 443; SSH restrito | idem; idealmente servidor distinto |
| Projeto Compose | `zia-staging` | `zia-production` |
| `API_HOST_PORT` | 18080 | 28080 |
| `TLS_DIR` | `/etc/zia/staging/tls` | `/etc/zia/production/tls` |
| Env file | `/etc/zia/staging.env` (chmod 600) | `/etc/zia/production.env` |

Medição do Sandbox no startup real da API (container read-only): cerca de 415 MiB e 33% de CPU em pico (`docs/evidence/b18/container_runtime_smoke.log`). Não substitui medição no VPS.

## B18.2 Separação staging/produção

O mesmo `docker-compose.vps.yml` serve os dois ambientes. Nunca compartilham estado: nomes de projeto distintos (prefixo de redes e volumes), env files distintos, `TLS_DIR` distinto, `API_HOST_PORT` obrigatório e distinto (o Compose falha sem ele) e credenciais separadas (chaves Testnet/demo nunca vão para produção). Evidência: `tests/test_b18_infrastructure_security.py::test_b18_staging_and_production_share_definitions_but_never_volumes` e `docs/evidence/b18/compose_structure_redacted.json` (projetos `zia-staging`/`zia-production`, volumes e redes isolados, só `api` publica `127.0.0.1`).

## B18.3 Preparação

1. Hardening Linux conforme `SECURITY_HARDENING_CHECKLIST.md`.
2. Clone em `/opt/zia-trader`, checkout de um commit revisado, registrar `git rev-parse HEAD`.
3. `cp .env.staging.example /etc/zia/staging.env`, preencher e `chmod 600`; dono root. Gerar `SECRET_KEY`, `AUTH_PASSWORD` e `METRICS_TOKEN` com `openssl rand -hex 32`.
4. `/etc/zia/secrets/metrics_token` (chmod 600) com o mesmo `METRICS_TOKEN`; montado só no Prometheus (`METRICS_TOKEN_FILE`).
5. Certificados em `TLS_DIR` (chmod 700): `fullchain.pem` + `privkey.pem`. A chave é montada só no nginx.
6. Cofre: `CREDENTIAL_VAULT_BACKEND=aws-kms`, `CREDENTIAL_VAULT_KMS_KEY_ID`, região; IAM restrita a `kms:Encrypt/Decrypt/GenerateDataKey` nessa chave. Sem a chave, o cofre falha fechado.

## B18.4 Build manual e imutável

```bash
cd /opt/zia-trader
SHA=$(git rev-parse --short HEAD)
docker build -t zia-trader:$SHA . && docker build -f Dockerfile.frontend -t zia-trader-frontend:$SHA .
docker image inspect --format '{{.Id}} {{.Config.User}}' zia-trader:$SHA   # registrar digest; deve ser nonroot:nonroot
```

Para promover, fixe `APP_IMAGE=zia-trader@sha256:<digest>` no env do ambiente. O CI não publica nem faz deploy.

## B18.5 Preflight e migrations

```bash
docker compose -p zia-staging -f docker-compose.vps.yml --env-file /etc/zia/staging.env run --rm --no-deps api python scripts/vps_preflight.py --strict
```

Backup completo antes de migrar (B18.7). O serviço `db-init` roda `alembic upgrade head` e `api`/`worker` dependem de sua conclusão; `REQUIRE_ALEMBIC_HEAD=true` bloqueia startup fora do head. Migração destrutiva exige aprovação e rollback revisado.

## B18.6 Subida e critérios de aceite

```bash
docker compose -p zia-staging -f docker-compose.vps.yml --env-file /etc/zia/staging.env up -d
docker compose -p zia-staging -f docker-compose.vps.yml ps                 # todos healthy
curl -fsS http://127.0.0.1:18080/livez
curl -fsS http://127.0.0.1:18080/readyz                                     # database/redis persistent=true
curl -fsS -H "Authorization: Bearer $METRICS_TOKEN" http://127.0.0.1:18080/metrics | head -3
curl -fsS https://<dominio>/                                            # via nginx TLS
```

Aceite: `execution_gates.live_trading_enabled=false`, `live_kill_switch=true`, sem engines (`AUTO_START_ENGINES=false`), `/metrics` 401 sem token, alertas do Prometheus (`--profile observability`) recebendo séries `zia_b18_*`. `REQUIRE_TLS_PROXY=true` é o padrão; só use `false` explicitamente durante bootstrap local, nunca em produção.

## B18.7 Rollback

| Situação | Ação |
|---|---|
| Imagem com defeito | trocar `APP_IMAGE` para o digest anterior e `up -d --no-deps --pull never api worker frontend` |
| Config com defeito | restaurar env file anterior (cópia datada fora do Git) e recriar |
| Readiness falhando após deploy | rollback de imagem + `docker compose logs --since 15m` |
| Migration defeituosa | parar api/worker, restore do backup pré-migração em base nova, validar e só então trocar |

Proibido no rollback: `down -v`, `docker system prune`, apagar volumes.

## B18.8 O que a B18 não validou no VPS

`docker compose up` completo (o daemon do Sandbox bloqueia redes bridge por `iptables raw`), capacidades do container DB com `cap_drop ALL`, TLS/firewall reais, permissões das credenciais Testnet e IAM KMS reais, e estabilidade de longa duração. Validar tudo no staging antes de qualquer produção. Produção com dinheiro real permanece fora de escopo e desativada.

# Atualização B19 — achados de runtime (2026-12-22)

A B19 validou o Compose completo no Sandbox em `network_mode: host`, porque o kernel não permite redes bridge (`iptables raw`). Os achados abaixo passam a valer para staging e produção.

| Item | Regra |
|---|---|
| Capacidades | `db`: CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID · `redis`: CHOWN, SETUID, SETGID, DAC_OVERRIDE (necessário para reler o AOF no restart) · `nginx`: CHOWN, SETUID, SETGID. `cap_drop: ALL` em todos |
| nginx read-only | tmpfs `/var/cache/nginx:size=16m`, `/var/run:size=1m`, `/tmp:size=64m,mode=1777` (forma de lista `- "/tmp:size=64m,mode=1777"`) |
| TLS | `fullchain.pem` e `privkey.pem` com `root:root 0600`; o master root do nginx não tem DAC_OVERRIDE |
| Build | Rodar **antes** de copiar o TLS para `deploy/tls`, ou com root/CI. Um build por usuário comum com TLS `root:0700` presente falha com `can't stat deploy/tls` |
| API | `API_HOST` (default `0.0.0.0`); publicar apenas `127.0.0.1:${API_HOST_PORT}`. `/metrics` só com `METRICS_TOKEN` (401 sem token; 404 no nginx) |
| Allowlist do proxy | `auth`, `users`, `exchange-credentials`, `decisions`, `integrations`, `core`, `trading`, `sniper`, `test_rate_limit`, `admin`, `order`, `status`, `market`, `logs`, `dashboard`, `runtime`, `models`, `system`, `api`, `token`, `login`, `logout`, `health`, `engines`, `ops`, `ws`, `ui`. Rotas novas da API precisam entrar aqui e no `deploy/frontend-nginx.conf` |
| Falha fechada | Sem Redis, `/readyz` → 503 e o worker não sobe (provado). Com PostgreSQL indisponível o comportamento é equivalente, mas não foi retestado na B19 |
| Rollback | Provado no Sandbox: `APP_IMAGE=zia-trader@sha256:<anterior>` + `up -d --no-deps --no-build api worker frontend` |
| Testnet | Spot Testnet não expõe `apiRestrictions` e aceita saque (saldo fictício). A prova de "saque desativado" é **obrigatória e pendente** para a chave Mainnet |

Aceite de staging continua o de B18.6. Nada disso substitui a validação no VPS.

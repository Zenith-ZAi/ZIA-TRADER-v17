# ENGINEERING B10 — PRONTIDÃO OPERACIONAL PARA VPS

Data: 2026-12-12 (UTC) · HEAD `649a763` · Nenhum deploy, Mainnet ou ordem real.

## 1. Veredito

O projeto está **pronto para VPS em shadow/paper** e **não está autorizado para
live**. O preflight estrito passou em 12/12 verificações usando PostgreSQL e
Redis locais no Sandbox, o compose VPS é sintaticamente válido, a head Alembic
está aplicada, o worker falha fechado e os artefatos de Nginx, Prometheus e
backup existem. O que falta é operacional: provisionar a VPS, executar o
preflight no host real, medir latência/throughput, rodar soak, ensaiar
backup/restore e obter modelo real qualificado.

## 2. Preflight executado

Comando:

```bash
DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
REDIS_URL=redis://127.0.0.1:6379/0 \
REQUIRE_ALEMBIC_HEAD=true \
.venv/bin/python scripts/vps_preflight.py --strict
```

Resultado: `status=passed`, `strict=true`, exit code 0. As 12 verificações
foram: configuração de startup, trading desabilitado, Alembic head, banco
alcançável, schema completo, banco persistente, Redis alcançável, Redis
persistente, arquivo de alertas Prometheus e diretórios `data`, `models` e
`logs` graváveis. O endpoint relatado foi `127.0.0.1:5432/zia_test` e o Redis
`127.0.0.1:6379/0`; **isso é evidência local, não de uma VPS provisionada**.

O preflight não acessa endpoints de trading, não envia ordens e não imprime
segredos. O campo `next_action` retornou “subir somente API/worker em modo
shadow/paper”.

## 3. Compose VPS

`docker compose --env-file <temporário> -f docker-compose.vps.yml config -q`
terminou com sucesso. O arquivo define `db`, `redis`, `db-init`, `api`,
`worker`, `market-snapshot-collector`, `model-drift-monitor`,
`monthly-backtest`, `nginx`, `prometheus` e `news-ingest`, com volumes para
PostgreSQL, Redis, dados, modelos, logs e Prometheus.

O serviço `api` usa `read_only: true`, `tmpfs /tmp`, `no-new-privileges` e
`cap_drop: ALL`; a porta publicada é `127.0.0.1:${API_PORT:-8000}`. O `db-init`
roda antes da API e o `redis` tem healthcheck. A API e o worker recebem
`ENVIRONMENT=production`, `AUTO_START_ENGINES=false`, `LIVE_TRADING_ENABLED=false`,
`LIVE_MODE=false`, `LIVE_KILL_SWITCH=true`, `SHADOW_MODE_ENABLED=true` e
`NEURAL_MODELS_ENABLED=false` por padrão. `BINANCE_MODE` é parametrizável, mas
live/mainnet é recusado pela validação de startup.

O Nginx escuta em 443 com TLS 1.2/1.3, certificado e chave montados, HSTS,
`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
`client_max_body_size 1m`, `limit_req` de 10 r/s com burst 20 e proxy para
`api:8000`. O certificado real e o domínio não foram provisionados nesta fase.

## 4. Banco e migrações

`alembic heads` retorna `b5a1c3e5f7d9 (head)`. `alembic current` com o
PostgreSQL `zia_test` retorna `b5a1c3e5f7d9 (head)`. O ciclo
upgrade/downgrade/upgrade é coberto em SQLite e PostgreSQL. O preflight exige
a head quando `REQUIRE_ALEMBIC_HEAD=true`, e o compose define essa flag como
`true` para API e worker.

A migração do equity ledger é append-only, recusa adotar tabela pré-existente e
bloqueia UPDATE/DELETE/downgrade com evidência. O backup do compose copia
PostgreSQL, Redis, dados, modelos e logs; o script não inclui `.env`, chaves ou
segredos e orienta que a restauração seja testada em projeto/volume separado.

## 5. Worker e lifecycle

O worker valida a configuração antes de abrir o banco, recusa SQLite quando
`REQUIRE_PERSISTENT_DATABASE=true`, exige Redis persistente quando
`REQUIRE_PERSISTENT_REDIS=true`, conecta o exchange, reconcilia e só inicia
motores se `AUTO_START_ENGINES=true` e a reconciliação estiver `ok`. Com a flag
padrão `false`, ele verifica a infraestrutura e encerra sem iniciar trading.
Isso é o comportamento correto para o primeiro deploy em shadow/paper.

O `db-init` aplica as migrações antes da API. O `api` depende de `db-init`
concluído e do Redis saudável. O `worker` depende das mesmas condições. A
reconciliação inicial é obrigatória antes de qualquer engine; falha ou estado
inconclusivo bloqueia o start.

## 6. Observabilidade e operação

`deploy/prometheus.yml` e `deploy/alert_rules.yml` existem. A aplicação expõe
`/metrics`, `/healthz` e `/health`, com correlation ID e logs JSON. O compose
inclui Prometheus e o preflight confirma o arquivo de regras. Não foi executado
um Prometheus real com scrape da API nesta fase, nem teste de alerta firing.

O `scripts/vps_backup.sh` exige `docker`, `timeout`, arquivo de ambiente,
diretório de backup e parâmetros positivos; faz `pg_dump` custom, `BGSAVE` do
Redis com polling de `rdb_saves`, copia o RDB, dados e modelos, e gera
`SHA256SUMS` e `MANIFEST` com `umask 077`. O script não foi executado contra
uma VPS provisionada nesta fase.

## 7. Requisitos antes do primeiro deploy

| Requisito | Estado | Ação |
| --- | --- | --- |
| VPS provisionada | Ausente | Criar host, DNS, firewall e acesso SSH |
| Preflight no host real | Não executado | Rodar `vps_preflight.py --strict` na VPS |
| TLS real | Não provisionado | Emitir certificado e validar `REQUIRE_TLS_PROXY=true` |
| Segredos de produção | Placeholders | Gerar `SECRET_KEY` ≥32 bytes, senhas fortes, cofre KMS |
| PostgreSQL/Redis persistentes | Disponíveis localmente | Provisionar no compose e validar healthchecks |
| Migração head | Aplicada localmente | Confirmar `alembic current` na VPS |
| Backup/restore | Script presente | Executar dump e restore em projeto separado |
| Modelo real qualificado | 0/6 | Treinar/validar em VPS antes de qualquer live |
| Latência/throughput/soak | Não medidos | Executar benchmark e soak autorizado |
| Browser E2E | Não executado | Validar `/ui` em navegador real |
| Autorização live | Não solicitada | Manter live desligado |

## 8. Sequência recomendada

Primeiro, provisionar a VPS e rodar o preflight estrito sem iniciar motores.
Depois, subir apenas PostgreSQL, Redis e a API em shadow, validar `/healthz`,
`/ui`, login, status e logs, e executar backup/restore em ambiente separado.
Em seguida, rodar o worker com `AUTO_START_ENGINES=false` para confirmar
reconciliação e dependências. Só então executar treino/walk-forward real e
medir latência/throughput/soak. A promoção de modelo e a autorização live são
etapas posteriores e exigem aprovação explícita.

## 9. Veredito operacional

**Prontidão para VPS shadow/paper: PASSED em artefatos e preflight local.**
**Prontidão para live: BLOCKED.** Não houve deploy, não houve Mainnet e não
houve ordem financeira real. O próximo passo é operacional, não uma nova
mudança de arquitetura.

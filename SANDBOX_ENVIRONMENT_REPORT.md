# SANDBOX_ENVIRONMENT_REPORT

Verificado em 2026-11-29 (UTC) no Manus Sandbox. Todos os dados abaixo foram
coletados por comando, não presumidos.

## 1. Plataforma

| Item | Valor verificado | Como foi verificado |
| --- | --- | --- |
| SO | Ubuntu 24.04 LTS (noble) | pacotes `postgresql 16+257build1.1` |
| Arquitetura | `aarch64` (ARM64) | `uv --version`, `psql -tAc "select version()"` |
| Python | 3.12.3 (system) | `python3 --version` |
| vCPU | 6 | `nproc` |
| Memória | 7 GiB total, ~6 GiB disponível | `free -g` |
| Disco | 48 GB (39 GB livres) | `df -h /home/ubuntu` |
| Docker | **ausente** | `which docker` |
| Redis | **ausente** | `which redis-server` |
| PostgreSQL | **16.15 instalado e operante** | `pg_ctlcluster 16 main start` + `psql` |
| Rede | saída HTTPS liberada (PyPI, GitHub) | `git clone`, `uv pip sync` |
| Git | 2.43.0, `GH_TOKEN` presente no ambiente | `git --version`, `env` |

Diferença relevante em relação ao CI: o runner do GitHub Actions é `x86_64`;
este Sandbox é `aarch64`. Wheels binários diferem, portanto "passou no Sandbox"
não implica "passou no CI" e vice-versa. O `requirements.lock` é universal e
resolveu corretamente nas duas arquiteturas.

## 2. Ambiente Python reproduzido

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -q --upgrade pip uv
uv pip sync --python .venv/bin/python --torch-backend cpu requirements.lock
uv pip check
```

Resultado:

- `uv 0.13.10`, sincronização com `requirements.lock` (hash-verificado): **EXIT 0**.
- `uv pip check`: **119 pacotes, todos compatíveis**.
- `pip install --require-hashes -r requirements.lock` **falha** neste ambiente:
  o lock resolve `torch==2.13.0+cpu`, que só existe no índice PyTorch. O CI usa
  `uv pip sync --torch-backend cpu`, que injeta esse índice. Use `uv`, não `pip`.
- `python -m compileall -q .`: sem erros.

## 3. PostgreSQL local (novo, desbloqueia integrações)

Antes deste incremento, o Sandbox não tinha PostgreSQL e 4 testes de integração
ficavam `SKIPPED` (registry, migrations, backup/restore). Agora:

```bash
sudo apt-get install -y postgresql postgresql-contrib   # 16.15
sudo pg_ctlcluster 16 main start
sudo -u postgres psql -c "ALTER USER postgres PASSWORD 'postgres';"
sudo -u postgres createdb zia_test
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"
```

`pg_isready`, `psql`, `pg_dump` e `pg_restore` 16 estão disponíveis em
`/usr/lib/postgresql/16/bin` (necessário no `PATH` para o teste de round-trip).

## 4. Resultado da suíte

| Cenário | Resultado |
| --- | --- |
| Suíte completa **com** PostgreSQL (`TEST_DATABASE_URL`) | **435 passed, 1 warning, 46,71 s** |
| Suíte anterior registrada em docs (sem PostgreSQL local) | ~266 passed, 4 skipped |

O único warning é `PendingDeprecationWarning` do parser de formulários do
Starlette (`import multipart`), externo ao código do projeto.

## 5. Limitações explícitas

1. **Efemeridade.** O Sandbox pode hibernar/resetar; apenas arquivos rastreados
   pelo Git sobrevivem com garantia. `.venv/`, o cluster PostgreSQL e pacotes
   APT podem desaparecer. Por isso `scripts/sandbox/setup_environment.sh` existe
   e o estado de execução é versionado em `.engineering/state/`.
2. **Sem Docker.** Build de imagem e smoke de container do CI não podem ser
   reproduzidos aqui; permanecem validados apenas no CI.
3. **Sem Redis.** Caminhos que dependem de lease Redis são exercitados por fakes
   (`tests/test_redis_lease_cleanup.py`), não por serviço real.
4. **Sem credenciais de exchange.** Nenhuma homologação de exchange real é
   possível; gate permanece aberto e documentado.
5. **Sem dataset OHLCV autorizado.** Treino OOS real continua bloqueado; ver
   `ENGINEERING_PHASE_TRACKER.md`.
6. **Recursos.** 6 vCPU/7 GiB não comportam treino pesado de LSTM/Transformer;
   isso exige VPS ou ambiente de treino dedicado.

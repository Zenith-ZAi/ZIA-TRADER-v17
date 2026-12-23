# Evidência do Redis de teste (2026-12-08)

Ambiente: Sandbox Manus `sandbox:root:SA6pCdyQFvRt3QNtDCcgH9`, Ubuntu 24.04, Python 3.12, venv do repositório. Nenhum resultado abaixo foi simulado; os comandos foram executados nesta sessão.

## Instalação e serviço

```
$ redis-server --version
Redis server v=7.0.15 sha=00000000:0 malloc=jemalloc-5.3.0 bits=64 build=9d5b9ad0902a17d6
$ redis-cli --version
redis-cli 7.0.15
$ bash scripts/sandbox/redis_test_env.sh start
Redis já ativo em redis://127.0.0.1:6379/0
ZIA_REDIS_TEST_URL=redis://127.0.0.1:6379/15 (gravado em /home/ubuntu/.zia/redis.env)
$ redis-cli -p 6379 ping
PONG
$ redis-cli -p 6379 info server | grep redis_version
redis_version:7.0.15
$ redis-cli -n 15 dbsize
(integer) 0
```

## Testes de serviço real

Com `ZIA_REDIS_TEST_URL=redis://127.0.0.1:6379/15`:

```
tests/test_redis_real_service.py: 11 passed in 9.13s
tests/test_b4_distributed_rate_limit.py: 7 passed, 1 warning in 3.06s
```

Os 7 testes de rate limit incluem seis cenários com Redis real (contador compartilhado entre dois processos, `retry_after` sem consumir cota, chave sem IP em claro, expiração da janela, middleware com 429 e `X-Forwarded-For` forjado) e um cenário de fallback local sempre executado.

## Caminho de skip

```
$ ZIA_REDIS_DISABLE=1 PYTHONPATH=.:tests python -m pytest -q -rs tests/test_redis_real_service.py
SKIPPED [1] tests/test_redis_real_service.py:189: ZIA_REDIS_TEST_URL ausente (integração Redis real desativada)
SKIPPED [1] tests/test_redis_real_service.py:204: ZIA_REDIS_TEST_URL ausente (integração Redis real desativada)
...
11 skipped in 0.04s
```

O skip continua explícito e contado como SKIPPED, nunca como PASSED.

## Suíte completa

```
677 passed, 2 warnings in 106.37s (0:01:46)
```

Comando: `source .venv/bin/activate && set -a && . ~/.zia/b4.env && set +a && unset DATABASE_URL && export PATH=/usr/lib/postgresql/16/bin:$PATH && export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test" && PYTHONPATH=.:tests python -m pytest -q`.

## Classificação

| Item | Estado |
| --- | --- |
| Redis 7.0.15 instalado e ativo | PASSED |
| `ZIA_REDIS_TEST_URL` no banco 15 | PASSED |
| `PING`/`PONG` | PASSED |
| `RedisCache` contra serviço real | PASSED — 11/11 |
| Rate limit distribuído contra Redis real | PASSED — 6/6 com serviço |
| Fallback local com Redis indisponível | PASSED |
| Skip explícito sem serviço | PASSED — 11 SKIPPED |
| Suíte completa | PASSED — 677/677 |

Observação operacional: o pacote `redis-server` é instalado com `apt-get` e pode ser perdido em um reset do Sandbox. Nesse caso, rode `sudo apt-get install -y redis-server redis-tools` e depois `bash scripts/sandbox/redis_test_env.sh start`; a suíte volta a executar os 11 testes reais.

# Redis de teste no Sandbox: o que faltava e como foi resolvido

Os 11 testes de `RedisCache` estavam SKIPPED porque não havia Redis instalado nem `ZIA_REDIS_TEST_URL` configurada no Sandbox. Agora o Redis 7.0.15 roda em loopback, o banco 15 é dedicado aos testes e a suíte fecha com **677 passed, 0 skipped**.

## Inspeção: nomes de variável e pontos de uso

A aplicação e os testes usam variáveis diferentes, o que explica a confusão inicial:

| Consumidor | Variável | Uso |
| --- | --- | --- |
| Aplicação (`infra/redis_cache.py`, `core/engine.py`, `core/manager.py`) | `REDIS_URL` | Cache, locks e autonomia |
| Testes de serviço real (`tests/test_redis_real_service.py`) | `ZIA_REDIS_TEST_URL` | Instância descartável, nunca a de produção |
| Rate limit distribuído (B4-RL) | `RATE_LIMIT_REDIS_URL` | Contador por IP/usuário |

Não existe referência a `REDIS_TEST_URL` (sem o prefixo `ZIA_`) no código; criar essa variável não desbloquearia nada. O `pytestmark` de `test_redis_real_service.py` lê exatamente `ZIA_REDIS_TEST_URL`.

O ambiente também não tinha `redis-server` nem `redis-cli` (o pacote Python `redis==5.0.7` estava no venv). A instalação anterior tinha sido perdida em um reset do Sandbox, como já previsto na política de ciclo de vida do ambiente.

## Provisionamento

O Redis foi instalado com `apt-get install redis-server redis-tools` (versão 7.0.15) e sobe por `scripts/sandbox/redis_local.sh`, que já existia: bind em `127.0.0.1`, `protected-mode yes`, sem senha porque só escuta loopback, `save ""` e `appendonly no` para não persistir dados de teste, `maxmemory 256mb` com `noeviction`.

O novo `scripts/sandbox/redis_test_env.sh` adiciona a camada de teste:

- `start` sobe a instância, valida `PING` no banco 15 e grava `~/.zia/redis.env` com permissão 600;
- `stop`, `status` e `env` completam o ciclo;
- o banco 15 isola os testes do banco 0 da aplicação.

`tests/conftest.py` lê `~/.zia/redis.env` antes da coleta, então a suíte usa o Redis real sem export manual. `ZIA_REDIS_DISABLE=1` força o caminho de skip, usado para provar que os testes continuam sendo reportados como SKIPPED quando o serviço não existe. Em CI sem o arquivo, o comportamento anterior (skip explícito) permanece.

## Isolamento e limpeza

Cada teste de `RedisCache` usa um prefixo `zia:test:<nome>:<uuid>` e apaga apenas as próprias chaves com `delete_state`. Nenhum teste chama `FLUSHDB`. Os testes de rate limit usam prefixo único por cenário (`RATE_LIMIT_KEY_PREFIX`), e o banco 15 é independente do banco da aplicação.

As chaves de rate limit guardam apenas o SHA-256 truncado do IP ou token. O IP em claro nunca é gravado no Redis nem aparece em logs; um teste verifica isso com `SCAN`.

## Falha do Redis

O rate limiter distribuído não derruba a API quando o Redis cai: ele registra `degraded=True`, cai para o contador local do processo e expõe isso em `health()`. Esse comportamento tem teste próprio com uma porta fechada. Em produção, a validação de startup exige `RATE_LIMIT_BACKEND=redis` e `RATE_LIMIT_REDIS_URL` válido, então o fallback silencioso não passa despercebido.

Os testes de `RedisCache` não têm fallback: sem `ZIA_REDIS_TEST_URL` eles ficam SKIPPED com motivo explícito, nunca PASSED.

## Checklist de aceite

| Requisito | Resultado |
| --- | --- |
| Serviço Redis operacional | PASSED — 7.0.15, `PING`/`PONG` |
| `ZIA_REDIS_TEST_URL` configurada | PASSED — `redis://127.0.0.1:6379/15` |
| `PING`/`PONG` | PASSED |
| Isolamento dos testes | PASSED — banco 15, prefixos únicos, sem `FLUSHDB` |
| Testes de integração Redis | PASSED — 11/11 |
| Suíte relevante | PASSED — 677 passed, 0 skipped |
| Caminho de skip | PASSED — 11 skipped com `ZIA_REDIS_DISABLE=1` |

A evidência bruta está em `docs/ENGINEERING_REDIS_TEST_EVIDENCE.md`.

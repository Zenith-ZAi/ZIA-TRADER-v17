# B4 — Redis real no Sandbox e fechamento da janela TOCTOU dos locks

Data: 2026-11-30T05:39Z · Ambiente: Sandbox Manus (aarch64) · Serviço: Redis
7.0.15 (pacote Ubuntu) · Cliente: `redis-py` 5.0.7 (já pinado em
`requirements.txt`, sem alteração de lockfile)

## Motivo

Até esta unidade, `RedisCache` era exercitado apenas por fakes e pelo fallback em
memória (`_InMemoryFallback`). Nenhum teste provava o comportamento real de
`SET NX EX`, TTL, `EVAL` ou concorrência entre processos — e era justamente aí
que o núcleo de execução apoiava a exclusividade de decisões.

## O que foi feito

1. **Serviço real no Sandbox.** `scripts/sandbox/redis_local.sh start|stop|status|url`
   sobe uma instância efêmera ligada a `127.0.0.1:6379` (sem systemd, dados em
   `/tmp/zia-redis`, `maxmemory 256mb`, `noeviction`, sem senha porque só escuta
   em loopback). O script valida o binário, espera `PING` e reporta a versão.
2. **Testes de integração gated.** `tests/test_redis_real_service.py` roda apenas
   com `ZIA_REDIS_TEST_URL` definido; sem a variável são 11 SKIPPED explícitos,
   então o CI continua sem serviço externo obrigatório.
3. **Detecção automática no runner.** `scripts/sandbox/run_tests.sh` exporta
   `ZIA_REDIS_TEST_URL` quando encontra Redis local ativo (e o remove no modo
   `unit`), de modo que a mesma suíte roda com serviço real na máquina de
   desenvolvimento e com skips no CI.
4. **Correção de correção (achado da unidade).** `renew_lock` e `release_lock`
   faziam `GET` seguido de `EXPIRE`/`DEL`. Entre as duas chamadas o TTL podia
   expirar e outro dono assumir o lock — e o `DEL` do dono antigo apagaria o lock
   do novo, quebrando a exclusividade. Agora as duas operações são um único
   `EVAL` com compare-and-swap no servidor (`_RELEASE_SCRIPT`, `_RENEW_SCRIPT`),
   mantendo o caminho `GET`/`DEL` apenas para o fallback em memória.

## Evidência

| Verificação | Resultado |
| --- | --- |
| `redis-server --version` | `7.0.15` |
| `RedisCache(...).is_persistent` | `True`, `health.backend == "redis"` |
| Round-trip de estado (dict/lista/str) e `delete_state` | ok |
| TTL: `expire=1` remove a chave após ~1,3 s | ok |
| Exclusividade entre duas instâncias (`SET NX EX`) | ok |
| Lease com TTL 2 s e renovação 1 s segue vivo após 3,2 s | ok |
| `release` idempotente e restrito ao token | ok |
| Dono antigo não libera lock tomado por novo dono após TTL | ok |
| `renew` por não-dono falha e não estende TTL | ok |
| 8 aquisições concorrentes → exatamente 1 vencedor | ok |
| Release/renew sem `GET` separado (regressão TOCTOU) | ok — apenas `EVAL` |
| Redis inalcançável → fallback em memória marcado como não persistente | ok |

Execução: `ZIA_REDIS_TEST_URL=redis://127.0.0.1:6379/0 python -m pytest
tests/test_redis_real_service.py -q` → **11 passed**.
Suíte completa com Redis e PostgreSQL reais: **511 passed, 2 skipped**
(os dois skips são os testes gated por credencial AWS do B3).

## Como reproduzir

```bash
sudo apt-get install -y redis-server          # se ainda não instalado
bash scripts/sandbox/redis_local.sh start
bash scripts/sandbox/run_tests.sh regression  # detecta o Redis automaticamente
bash scripts/sandbox/redis_local.sh stop      # ao terminar
```

## Limites conhecidos

- O Redis local é **efêmero** (`save ""`, `appendonly no`): serve para validar
  semântica de lock e estado, não durabilidade. Em produção o requisito segue
  `REQUIRE_PERSISTENT_REDIS=true` com instância gerenciada.
- `is_persistent` significa "backend Redis real", não "disco durável" — a
  distinção já existia e não foi alterada.
- O `EVAL` exige Redis 2.6+; o mínimo suportado continua coberto pelo fallback
  para clientes sem `eval`? Não: se o backend real não suportar `EVAL`, a
  renovação/liberação falha fechada (retorna `False` e loga), nunca cai para o
  caminho não atômico.

# ENGINEERING_COMMIT_LEDGER

Registro de commits por unidade lógica validada. SHA preenchido após o push.

## Baseline herdado

| SHA | Escopo | Testes |
| --- | --- | --- |
| `a77d96f` | `test: configure pytest import path` | infra de descoberta |
| `581b9c6` | `fix: harden model feature and artifact contracts` (RSI, schema `v2`, bundle fail-closed, regime OHLC) | 435 passed com PostgreSQL local |

PR [#39](https://github.com/Zenith-ZAi/ZIA-TRADER-v17/pull/39) — `OPEN`,
`MERGEABLE`, base `master` `360073b`.

## Unidade 1 — 2026-11-29 — Harness de sandbox e estado persistente

**Escopo:** `scripts/sandbox/setup_environment.sh`, `scripts/sandbox/run_tests.sh`,
`scripts/sandbox/checkpoint.py`, `.engineering/` (state/checkpoints/logs),
`SANDBOX_ENVIRONMENT_REPORT.md`, `ENGINEERING_PHASE_TRACKER.md`,
`ENGINEERING_PROTECTED_BASELINE.md`, `ENGINEERING_COMPLETION_AUDIT.md`,
`ENGINEERING_DEPENDENCY_MAP.md`, `ENGINEERING_BLOCKERS.md`, este ledger.

**Por que:** cada sessão do Sandbox era reconstruída do zero, consumindo tokens
em redescoberta. O harness torna o ambiente reproduzível em um comando e o
estado auditável no Git.

**Validação:** `setup_environment.sh` executado (venv + `uv pip sync` + `uv pip
check` 119 pacotes + PostgreSQL); `run_tests.sh regression` executado;
`checkpoint.py` gerou checkpoint com hashes de arquivos protegidos.

## Unidade 2 — 2026-11-29 — Concorrência e idempotência do registry

**Arquivos:** `learning/model_registry.py`,
`tests/test_model_registry_concurrency.py`.

**Defeito:** na corrida entre dois `register()` da mesma versão, o perdedor
recebia `IntegrityError` cru (`duplicate key value violates unique constraint
"model_registry_version_key"`), vazando detalhe de schema e quebrando a
idempotência esperada.

**Correção:** captura `IntegrityError`, faz rollback e reconsulta a versão:
hashes iguais ⇒ devolve a linha vencedora (idempotente, sem duplicar métricas);
hashes diferentes ⇒ `ValueError("versão já registrada com hashes diferentes")`.
Se a linha não existir, re-levanta (fail-closed).

**Testes:** 5 casos contra PostgreSQL real — ativação concorrente com uma única
`active`, registro idêntico concorrente idempotente, conflito de hash, e dois
testes determinísticos de corrida perdida (hook em `Session.flush`).

**Regressão:** suíte completa **440 passed, 1 warning** (era 435).

**Contratos protegidos:** `artifact_sha256` inalterado; 3 parametrizações de
bundle incompleto continuam passando; nenhum limiar/sinal/permissão tocado.

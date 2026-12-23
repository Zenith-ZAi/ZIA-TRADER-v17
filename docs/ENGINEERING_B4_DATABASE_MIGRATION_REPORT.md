# ENGINEERING_B4_DATABASE_MIGRATION_REPORT

Migração da Fase B4 em PostgreSQL 16.
Arquivo: `migrations/versions/b4f7c2e9a1d8_identity_and_exchange_credentials_v1.py`
Revision: `b4f7c2e9a1d8` · Down revision: `d4b8f1c7a2e5` (head da B3) · Novo head.

---

## 1. Escopo

Migração **puramente aditiva**: nenhuma tabela B1/B2/B3 é alterada. Cria 12
tabelas, índices, constraints e, apenas em PostgreSQL, RLS `FORCE` + 8 policies
nas duas tabelas de credencial.

Ordem de criação (respeitando FKs):

1. `app_user_v1`
2. `auth_session_v1` → `app_user_v1`
3. `auth_refresh_token_v1` → `auth_session_v1`
4. `auth_login_attempt_v1`
5. `auth_audit_event_v1`
6. `password_reset_v1` → `app_user_v1`
7. `user_mfa_v1` → `app_user_v1`
8. `user_secret_ciphertext_v1` → `app_user_v1`
9. `exchange_credential_v1` → `app_user_v1`
10. `exchange_credential_ciphertext_v1` → `exchange_credential_v1`/`app_user_v1`
11. `live_authorization_v1` → `app_user_v1`
12. `execution_control_v1`

---

## 2. Constraints e índices relevantes

- UUID canônico: `length(id)=36 AND lower(id)=id` com hífens nas posições 9, 14,
  19 e 24. Na credencial a coluna é `credential_id`
  (`_UUID_CREDENTIAL = _UUID.replace("id", "credential_id")`).
- `auth_refresh_token_v1.token_hash` **unique** (SHA-256).
- `uq_live_authorization_v1_user` unique em `user_id` (uma autorização por
  usuário, com histórico por status/expiração).
- Índices por usuário/tempo: `ix_auth_session_v1_user_id`,
  `ix_auth_session_v1_expires_at`, `ix_auth_refresh_token_v1_session_id`,
  `ix_auth_audit_event_v1_created_at`, `ix_password_reset_v1_user_id`,
  `ix_exchange_credential_v1_user_id`,
  `ix_exchange_credential_ciphertext_v1_credential`, entre outros.
- Índice parcial de credenciais ativas usa `sa.text("status IN (...)")` para
  funcionar em SQLite e PostgreSQL.
- Check constraints de status: usuário, sessão, refresh, reset, MFA, credencial,
  autorização live e controle de execução.
- `exchange_credential_v1.status` usa `VARCHAR(24)` (comporta
  `pending_validation`, 18 caracteres) — corrigido durante a validação em
  PostgreSQL; o modelo em `database.py` foi alinhado.
- `execution_control_v1.scope_key` é único (`global` ou `user:<uuid>`).

---

## 3. RLS (PostgreSQL)

```sql
ALTER TABLE exchange_credential_v1 ENABLE ROW LEVEL SECURITY;
ALTER TABLE exchange_credential_v1 FORCE ROW LEVEL SECURITY;
-- idem para exchange_credential_ciphertext_v1
```

Policies (4 por tabela):

| Policy | Comando | Expressão |
| --- | --- | --- |
| `*_owner_select` | SELECT | `user_id = current_setting('app.user_id', true)` |
| `*_owner_insert` | INSERT | `WITH CHECK (user_id = current_setting('app.user_id', true))` |
| `*_owner_update` | UPDATE | `USING` + `WITH CHECK` com o mesmo predicado |
| `*_owner_delete` | DELETE | `user_id = current_setting('app.user_id', true)` |

A aplicação define `app.user_id` por transação (`SET LOCAL` via
`security/db_scope.apply_user_scope`). Sem o setting, `current_setting(..., true)`
retorna `NULL` e nenhuma linha é acessível (fail-closed). O `FORCE` garante que
o dono da tabela também seja submetido às policies; superusuários ainda as
ignoram, por isso o teste usa a role `zia_b4_app`.

Em SQLite as policies não existem; o isolamento é garantido pelo filtro de
backend (`user_id` em toda consulta), coberto por testes.

---

## 4. Ciclo de migração validado

Banco dedicado `zia_b4_mig_manual` (PostgreSQL 16):

```text
alembic upgrade head      → b4f7c2e9a1d8 (head)
alembic downgrade base    → 0 tabelas de aplicação restantes
alembic upgrade head      → OK
alembic check             → No new upgrade operations detected.
```

Saídas literais:

```text
INFO  [alembic.runtime.migration] Running upgrade d4b8f1c7a2e5 -> b4f7c2e9a1d8, B4 — multi-user identity, sessions and per-user exchange credentials.
b4f7c2e9a1d8 (head)
exchange_credential_ciphertext_v1 rls=true force=true
exchange_credential_v1 rls=true force=true
INFO  [alembic.runtime.migration] Running downgrade 8d429f0ec081 -> , initial versioned schema
0
INFO  [alembic.runtime.migration] Running upgrade d4b8f1c7a2e5 -> b4f7c2e9a1d8, ...
No new upgrade operations detected.
```

Teste automatizado `tests/test_database_migrations.py`: **4 passed** (SQLite e
PostgreSQL), incluindo upgrade idempotente, verificação de índices, PK composta
de candles, `command.check` e ciclo completo.

---

## 5. Estratégia de teste e isolamento

- O teste PostgreSQL de ciclo completo agora cria um banco dedicado
  `zia_b4_mig` (DROP/CREATE com `WITH (FORCE)`) em vez de usar `zia_test`. Isso
  evita conflito com fixtures de backup/RLS que escrevem em `zia_test` e fazem o
  guard de downgrade bloquear corretamente.
- `migrations/env.py` dá precedência a `DATABASE_URL` sobre `alembic.ini`; o
  teste define a variável durante o `upgrade` e restaura ao final.
- O fixture legado (`test_initial_migration_adopts_legacy_create_all_schema`)
  remove as 12 tabelas B4 antes do `create_all`, porque a revisão B4 é
  fail-closed para tabelas pré-existentes.

---

## 6. Compatibilidade e desempenho

- Sem backfill: não há dados existentes a migrar; usuários são criados por
  bootstrap de admin.
- As tabelas de sessão crescem com o uso; índices por `user_id` e `expires_at`
  suportam limpeza periódica. Recomenda-se job de expurgo de sessões/refresh
  expirados (não implementado na B4).
- `exchange_credential_ciphertext_v1` mantém versões; a revogação remove os
  blobs, mantendo apenas metadados.
- A migração é compatível com SQLite (dev/testes) e PostgreSQL (produção); RLS é
  aplicado apenas quando o dialeto é PostgreSQL.

---

## 7. Rollback

```bash
DATABASE_URL=postgresql+psycopg2://<user>:<pass>@<host>:5432/<db> alembic downgrade d4b8f1c7a2e5
```

O downgrade remove as policies, desabilita/descarta RLS e remove as 12 tabelas na
ordem inversa. **Atenção:** o downgrade apaga identidades, sessões, credenciais e
autorizações live; em produção, exportar antes (`pg_dump`) e executar em janela
controlada. Como a migração é aditiva e a B3 não depende dela, o rollback não
afeta tabelas anteriores.

---

## 8. Evidência de estado final

- `alembic current` no banco migrado: `b4f7c2e9a1d8 (head)`.
- `tests/test_client_scope.py` espera `b4f7c2e9a1d8` como head.
- Suíte completa na primeira revisão: `634 passed, 13 skipped`; após a B4-LIVE,
  `677 passed, 0 skipped` (ver seção 9).

---

## 9. Adendo 2026-12-08 — armadura de execução live

A B4-LIVE acrescentou uma segunda revisão aditiva à cadeia:

```text
d4b8f1c7a2e5 (head da B3)
  └─ b4f7c2e9a1d8 — identidade, sessões e credenciais por usuário
       └─ b4d2e4f6a8c0 — live_execution_arm_v1 (novo head)
```

`live_execution_arm_v1` guarda a armadura de execução real por par
(`user_id`, `credential_id`): `armed_at`, `expires_at` (TTL máximo de 24 h),
`reason`, `armed_by`, estado de revogação e timestamps. Há FK para
`app_user_v1` e `exchange_credential_v1`, PK própria e índice de expiração para
permitir expurgo. O downgrade remove a tabela e seus índices, sem tocar nas 12
tabelas anteriores.

O ciclo `upgrade head → downgrade base → upgrade head` de
`tests/test_database_migrations.py` resolve o head dinamicamente, então passou a
cobrir `b4d2e4f6a8c0`; `tests/test_client_scope.py` também foi atualizado para
esperar esse head. O fixture legado passou a remover `live_execution_arm_v1`
antes do `create_all`.

Evidência final desta rodada: suíte completa `677 passed, 0 skipped` e
`scripts/homologation/b4_real_evidence.py` com `31 passed`,
`resultado_real=PASSED`. As saídas literais da seção 4 são da primeira revisão
(`b4f7c2e9a1d8`); a revisão `b4d2e4f6a8c0` é validada pelos testes acima, não
por logs colados manualmente.

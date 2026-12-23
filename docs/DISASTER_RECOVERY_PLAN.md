# ZIA-TRADER-v17 — Plano de Recuperação de Desastres (B18)

Abrangência: PostgreSQL (estado operacional, intents, reconciliação, Ledger, backtests), Redis (cache, rate limit, locks), volumes da aplicação (`app_data`, `app_models`, `app_logs`), configuração e imagens. Nenhuma operação deste plano ativa trading real.

## 1. Objetivos

| Métrica | Staging | Produção (somente shadow/paper/Testnet) |
|---|---|---|
| RPO (perda máxima aceitável) | 24 h (backup diário) | 1 h (backup horário + WAL contínuo quando ativado) |
| RTO (tempo de recuperação) | 4 h | 2 h |

Enquanto `AUTO_START_ENGINES=false`, um desastre não pode causar perda financeira: o pior caso é perder dados de pesquisa, que são recuperados do backup.

## 2. Backup (ferramentas existentes)

| O que | Como | Retenção |
|---|---|---|
| PostgreSQL | `scripts/db_backup.sh` → `.dump` custom comprimido + `.sha256`, diretório 0700 | 14 dias (`BACKUP_RETENTION_DAYS`) |
| VPS completo | `scripts/vps_backup.sh` → pg_dump + Redis `BGSAVE`/dump.rdb + dados/modelos + `SHA256SUMS` + `MANIFEST` | conforme `BACKUP_ROOT` |
| Modelos e datasets | volumes `app_models`, `app_data` | mesma janela |
| Configuração | cópia datada de `/etc/zia/<env>.env` e `TLS_DIR` em armazenamento cifrado fora do Git | manter as últimas 5 versões |
| Imagens | digests `sha256:` anotados por deploy | manter 2 versões anteriores |

Backups ficam fora do servidor (bucket cifrado com versionamento e bloqueio de exclusão, ou outro host), nunca em `deploy/secrets/` do repositório. Testar a restauração mensalmente no staging.

## 3. Procedimento de restauração (validado no Sandbox)

```bash
# 1. Nunca restaurar sobre o banco em uso.
#    Criar base vazia (RDS/instância nova ou CREATE DATABASE destino_vazio)
# 2. Verificar checksum (obrigatório)
cd /var/backups/zia && sha256sum --check zia-<stamp>.dump.sha256
# 3. Restaurar
DATABASE_URL='postgresql://restore_user:<senha-por-env>@db:5432/destino_vazio' \
SOURCE_DATABASE_URL='postgresql://.../origem' \
  bash scripts/db_restore.sh /var/backups/zia/zia-<stamp>.dump
# Destino remoto exige, além disso:
#   RESTORE_OPERATOR_APPROVED=true RESTORE_CONFIRM_DATABASE=destino_vazio
# 4. Validar
#   - contagem/md5 por tabela (mesmo algoritmo de tests/test_b18_restore_integration.py)
#   - alembic current == alembic heads
#   - saldo do Ledger (equity ledger) e posições reconciliadas com o broker (shadow/Testnet)
```

Garantias do script (evidência: `docs/evidence/b18/restore_integration_evidence.json`): recusa checksum ausente ou adulterado (exit 3 / != 0), recusa destino com qualquer tabela pública ("Destino já contém tabelas; restauração sobre dados existentes proibida"), bloqueia origem = destino, exige aprovação explícita e nome exato para destino remoto, não usa `--clean`/`--if-exists` e roda `pg_restore --exit-on-error`. Senhas nunca aparecem em argumentos, stdout ou stderr. A validação real na B18 restaurou **55 tabelas / 1564 linhas** com fingerprints idênticos e `alembic_version=b16f4a9c8e21`.

## 4. Cenários

| Cenário | Detecção | Resposta | Recuperação |
|---|---|---|---|
| PostgreSQL indisponível | `/readyz` 503, alerta `ZiaApiReadinessFailing` | não iniciar engines; kill switch permanece ativo | restaurar serviço; se dados corrompidos, seção 3 |
| Redis indisponível | `/readyz` 503 (Redis persistente obrigatório) | API/worker falham fechado; não há fallback para memória em VPS | reiniciar Redis (AOF); rate limit e locks voltam a funcionar; sessões JWT continuam válidas |
| Worker travado | `ZiaWorkerHeartbeatStale` (>5 min) | reiniciar container worker | heartbeat e reconciliação; engines continuam desligadas sem `AUTO_START_ENGINES=true` |
| Divergência de Ledger/broker | `ZiaReconciliationDivergence` | entradas bloqueadas até reconciliação `ok` | conciliar manualmente, documentar incidente |
| VPS perdida | provedor/infra | restaurar em VPS nova pelo runbook | clone, env, TLS, cofre, imagens por digest, backup |
| Chave/segredo comprometido | relatório/anomalia | revogar chave na Binance/KMS, rotacionar `SECRET_KEY` (invalida sessões), rotacionar `METRICS_TOKEN` | re-emitir credenciais no cofre com permissões mínimas (operador) |
| Imagem com falha | readiness pós-deploy | rollback para digest anterior | ver runbook B18.7 |
| Falha de migration | `db-init` falha, startup bloqueado por `REQUIRE_ALEMBIC_HEAD` | parar api/worker | restore do backup pré-migração em base nova |

## 5. Redis

Redis usa AOF (`appendfsync everysec`) e `requirepass` no Compose VPS. Perder o Redis não perde estado financeiro (o Ledger e intents ficam no PostgreSQL); perde-se cache, contadores de rate limit (janela curta) e locks de decisão, que expiram em `DECISION_LOCK_TTL_SECONDS=30`.

## 6. Resposta a incidentes

1. **Conter**: kill switch (`POST /admin/kill-switch`) e, se necessário, `docker compose stop worker`.
2. **Avaliar**: `/readyz`, logs JSON (`correlation_id`), alertas, divergência de reconciliação.
3. **Erradicar**: aplicar correção por imagem imutável, config revisada ou restore.
4. **Recuperar**: critérios de aceite do runbook B18.6.
5. **Aprender**: post-mortem com linha do tempo, causa raiz e ação preventiva; sem dados sensíveis no relato.

Comunicação: responsável técnico notifica o dono do projeto em até 30 min para incidentes críticos. Nenhuma ação irreversível (drop de dados, `down -v`, rotação de credenciais de produção) sem aprovação humana.

## 7. Testes de recuperação já executados (Sandbox)

| Teste | Resultado | Evidência |
|---|---|---|
| Backup + restore real isolado com checksum e fingerprints | 2 passed | `restore_integration.log`, `restore_integration_evidence.json` |
| Roundtrip B16 `test_pg_dump_restore_matches_table_counts_and_checksums` | passed (com `TEST_DATABASE_URL`) | `full_suite_final.log` |
| Checksum ausente / adulterado recusados | passed | `tests/test_b18_infrastructure_security.py` |
| Recusa de destino não vazio e de destino remoto sem aprovação | passed | `restore_integration.log` |
| Restart de API container com PostgreSQL/Redis reais | `/readyz` 200 após ~20 s | `container_runtime_smoke.log` |
| `vps_backup.sh` | coberto por `tests/test_vps_backup.py` | `focused_regression.log` |

Pendente no VPS: backup agendado, teste de restauração em servidor limpo, WAL arquivamento e teste de desastre completo (RTO real).

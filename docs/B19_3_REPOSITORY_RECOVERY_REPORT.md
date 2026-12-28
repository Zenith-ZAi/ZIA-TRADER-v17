# B19.3 — Repository Recovery and Consolidation (Relatório de Engenharia)

Repositório `Zenith-ZAi/ZIA-TRADER-v17` · Execução 2026-12-27/28 (AST) · Sandbox Manus · Base: `c47173b` (`v17.0.0-b19.1-rc1`) → `fd9bb4a` (master após B19.3)

## 1. Classificação final

| Entrega | Status |
|---|---|
| Backend B1–B19.1 + CI reparado + painel React (PR #50) | **IMPLEMENTED · TESTED · MERGED** |
| WebAuthn passkeys MFA (PR #35) | **IMPLEMENTED · TESTED · MERGED** (UI do painel e autenticador real: PENDING) |
| Cofre KMS com lease tenant-scoped (PR #36) | **IMPLEMENTED · TESTED · MERGED** (KMS real: PENDING — VPS) |
| Gateway de exchange read-only fail-closed (PR #37) | **IMPLEMENTED · TESTED · MERGED** (homologação Testnet e adapter real: PENDING) |
| Fundação do ledger autoritativo, schema-only (PR #38) | **IMPLEMENTED · TESTED · MERGED** (produtor/reconciliador/consumidor: PENDING — decisão de produto) |
| README consolidado, CI Alembic single-head, proxy nginx (PR #55) | **IMPLEMENTED · TESTED · MERGED** |
| Validação no VPS (KMS, RLS real, Testnet contínua, soak, TLS público) | **PENDING** |
| Produção | **PRODUCTION NOT ACCEPTED** |

## 2. Pull Requests desta fase

| PR | Branch | Merge no master | Conteúdo |
|---|---|---|---|
| #50 | `upgrade/b19-repository-consolidation` | `4562230` | CI reparado, datasets certificados, React `/app/` |
| #51 | `integration/b19.3-passkeys` | `0d91aa6` | #35 rebaseado, webauthn 3.0.1, cabeça `e8c4b70d2a91` |
| #52 | `integration/b19.3-vault` | `c211832` | #36 consolidado, cabeça `f72c4a8e1d90` |
| #53 | `integration/b19.3-gateway` | `270c42b` | #37 cherry-pick (`37bcd62`, `252ecb7`) |
| #54 | `integration/b19.3-ledger` | `4a77e80` | #38 consolidado, cabeça final `d8a11c4e52f0` |
| #55 | `integration/b19.3-final` | `fd9bb4a` | README, CI Alembic, nginx |

Todos com CI verde (audit, test, secrets, frontend, container). Os PRs originais #35–#38 foram comentados com o link do PR de integração e **permanecem abertos** (não autorizado fechá-los).

## 3. Cadeia de migrations

Antes: quatro heads irmãs saindo de `c3f1e2a9b7d4` (passkeys `e8c4b70d2a91`, vault `f72c4a8e1d90`, gateway — empilhado no vault — e ledger `d8a11c4e52f0`).

Depois: cabeça única

```
… → c3f1e2a9b7d4 → d4b8f1c7a2e5 → … → b16f4a9c8e21 → e8c4b70d2a91 (passkeys)
    → f72c4a8e1d90 (lease vault) → d8a11c4e52f0 (ledger autoritativo)
```

Validado: `alembic heads` = 1; upgrade limpo em PostgreSQL 16 vazio; `alembic check` sem operações pendentes; downgrades de dados recusados (fail-closed). Novo passo de CI exige exatamente uma cabeça.

## 4. Causas-raiz e correções

| Defeito | Causa | Correção |
|---|---|---|
| Cabeças Alembic irmãs | PRs de novembro sobre `360073b`/`c3f1e2a9b7d4` | `down_revision` reencadeado em ordem de integração |
| `webauthn` ausente | dependência só na branch do #35 | `requirements.txt` + lock regenerado (uv, hashes) |
| Teste WS de passkey falhando | `authenticate_websocket` reescrita no B14 (async, 1º frame JSON, recusa `?token=`) | teste adaptado ao contrato atual, mesmas asserções |
| Cofre duplicado | master tem cofre de produção B3/B4; #36 traz outro | #36 integrado como caminho adicional (`core/credential_vault.py`, tabelas próprias); cofre de produção e validação `CREDENTIAL_VAULT_BACKEND` mantidos |
| Teste homônimo | `tests/test_credential_vault.py` nos dois lados | #36 → `tests/test_credential_vault_lease.py` |
| Validação de startup conflitante | flags `CREDENTIAL_VAULT_*` do #36 contradiziam a política do master | mantida a do master; flags do lease vault desligadas por padrão |
| `database_manager` divergente no #38 | guards SQLite inline no master | funções `configure_sqlite_engine`/`install_sqlite_append_only_guards` extraídas e compartilhadas |
| `test_client_scope` alterado pelos PRs | cada PR fixava sua própria cabeça | restaurado `upgrade head` + cabeça única esperada |
| Proxy nginx sem rotas novas | regex antiga | `passkey`, `market-data`, `metrics`, `healthz`, `readyz` incluídos |

Nenhum gate de segurança ou financeiro foi aprovado automaticamente: `PASSKEY_MFA_REQUIRED`, `PASSKEY_ENROLLMENT_ENABLED`, `CREDENTIAL_VAULT_ENABLED` e `EXCHANGE_GATEWAY_READ_ONLY_ENABLED` continuam `false` por padrão (este último é recusado em produção).

## 5. Validação

| Verificação | Resultado |
|---|---|
| Suíte completa, master `4a77e80` (PostgreSQL, com modelos) | **974 passed, 0 failed, 8 skipped, 1 deselected** |
| Simulação CI em worktree limpa (sem modelos/PG) | **953 passed, 0 failed, 30 skipped** |
| Passkeys / vault / gateway / ledger (foco) | 48 + 33 + 38 testes dedicados, todos ok |
| Frontend build + contrato | ok (71 rotas HTTP + 1 WS; 9 caminhos do painel resolvidos) |
| Alembic (PostgreSQL vazio) | 1 cabeça; upgrade até `d8a11c4e52f0`; `alembic check` ok |
| Gitleaks (snapshot) | 0 achados |
| CI GitHub | verde em #50–#55 |

Skips explícitos: integrações opt-in (PostgreSQL externo, Testnet/WS Testnet, KMS real) e `local_model_artifacts` (candidatos B12 não versionados).

## 6. Limpeza (Fase 4)

Nenhum arquivo foi removido: os candidatos (`teste_testnet.py`, `attached_assets/`, relatórios raiz) aparecem em relatórios/ledgers de commits anteriores ou são referências de rollback, e a instrução exige remover apenas arquivos verificados como obsoletos. `replit.md` mantido por documentar a execução.

## 7. Bloqueadores remanescentes (VPS / externos)

Staging controlado no VPS (`docs/B19_1_VPS_READINESS_CHECKLIST.md`); KMS/IAM real e modo `database` + RLS com tenants reais; WebAuthn com autenticador e RP ID reais; gateway ligado ao runtime só após homologação Testnet; produtor/reconciliador do ledger autoritativo; proxy via rede bridge do Compose; soak; rotação das credenciais Testnet/AWS/CoinGecko/Alpha Vantage compartilhadas em chat.

## 8. Rollback

Cada merge tem PR com instrução de `git revert -m 1 <merge-sha>`; downgrades de migrations só com tabelas vazias. Ponto de restauração: `c47173b` (`v17.0.0-b19.1-rc1`). Imagens anteriores continuam selecionáveis via `APP_IMAGE`/`FRONTEND_IMAGE`.

# Estratégia de merge — PR #39

Levantado em 2026-11-29T18:20Z, atualizado em 2026-11-30T01:22Z. Base `master`,
head `fix/ai-model-contracts`.

## Estado verificado

| Item | Valor |
| --- | --- |
| Estado | `OPEN`, não-draft, `mergeable=MERGEABLE`, `mergeStateStatus=CLEAN` |
| Commits | 14 |
| Arquivos | 50 |
| Diff | +3942 / −23 |
| CI | `test` SUCCESS (1m32s), `container` SUCCESS (1m37s), CodeRabbit `SKIPPED` |
| Revisão humana | **nenhuma** (`reviewDecision` vazio) |
| Proteção de `master` | **ausente** (`Branch not protected`) — sem required checks/reviews |
| Dependências/migrations | **alteradas de propósito**: `boto3==1.43.62` no `requirements.txt`/`requirements.lock` (hash-pinned) e migração aditiva `d4b8f1c7a2e5` (`credential_ciphertext_v1`); `Dockerfile` intacto |
| Scan de segredos no diff | limpo (sem chaves AWS/GitHub/privadas) |
| Suíte local (PostgreSQL 16) | **500 passed**, 0 failed, 0 xfail |

## Riscos

1. **Escopo amplo em um PR**: contratos de IA, harness de engenharia, segurança
   (WS, tenancy, cofre) e testes. Revisar tudo de uma vez é caro; o histórico de
   commits separados por unidade é o que dá rastreabilidade.
2. **Sem revisão humana e sem branch protection**: nada bloqueia tecnicamente um
   merge de código não revisado. O CI verde é a única barreira automática.
3. **Sem homologação de produção**: o PR não habilita live, autonomia, ensemble
   runtime, ordens reais nem multi-tenant. Não deve ser lido como "pronto para
   produção".
4. **KMS sem integração real**: `boto3` está no lock e o store é durável, mas
   não houve teste contra AWS KMS real; aprovar o PR não homologa o cofre.
5. **Migração nova**: `d4b8f1c7a2e5` precisa ser aplicada no deploy antes de
   habilitar `CREDENTIAL_VAULT_BACKEND=aws-kms`; sem a tabela o cofre falha
   fechado (`VaultError`), não cai para env.

## Estratégia recomendada: squash merge

O histórico de `master` já é squash por PR (`feat: ... (#34)`), e este branch tem
commits de documentação intermediários que não agregam ao `master`. Squash
mantém a linha principal linear e um único ponto de reversão.

**Título sugerido**

```
feat: contratos de modelo, harness de engenharia e hardening de segurança (#39)
```

**Corpo sugerido (resumo por unidade)**

```
Contratos de IA: RSI/schema v2/bundle fail-closed, regime OHLC (herdado de #39)
Registry: concorrência determinística (register idempotente) + lock simétrico
Engenharia: harness de sandbox, estado de execução e relatórios auditáveis
Segurança: WS por header Bearer; single-tenant explícito (B8); cofre fail-closed (B3)
Testes: 500 passed com PostgreSQL 16 real; nenhum xfail
Dependências: boto3/botocore/s3transfer/jmespath hash-pinned no lock
Migração: d4b8f1c7a2e5 (credential_ciphertext_v1, aditiva, downgrade bloqueado)
Fora de escopo: live trading, autonomia, multi-tenant, homologação de exchange/KMS
```

**Procedimento**

1. Rebase/merge de `master` no branch **antes** (garantir `CLEAN` sem surpresa):
   `git fetch origin && git merge origin/master` — hoje `master` é ancestral, então
   não há conflito esperado.
2. Reexecutar `bash scripts/sandbox/run_tests.sh regression` no commit final.
3. Squash merge via API:
   `gh pr merge 39 --squash --subject "<título>" --body "<corpo>"`
4. **Não** deletar o branch automaticamente (`delete_branch_on_merge=false`);
   manter `fix/ai-model-contracts` até o pós-merge verde e então decidir.
5. Criar tag de engenharia no commit do merge, por exemplo
   `v0.2.0-eng-contracts-security`.

## Checklist pré-merge (executado/verificável)

- [x] CI `test` + `container` verdes no head atual
- [x] Suíte local completa com PostgreSQL real, 0 failed, 0 xfail
- [x] Contratos protegidos intactos (RSI, schema v2, bundle, regime)
- [x] Dependências e migração revisadas e justificadas (boto3 + `credential_ciphertext_v1`); Dockerfile/compose intactos
- [x] Sem segredos no diff
- [x] Gates de execução seguem fechados (live/autonomia/neural)
- [ ] Revisão humana registrada — **pendente** (CodeRabbit não substitui)
- [x] Aprovação explícita do proprietário para o merge — concedida em 2026-11-30,
  condicionada a fechar B3 (boto3 + store durável) e iniciar B2 antes do merge

## Pós-merge

1. Confirmar CI em `master` no commit do squash.
2. Rodar a suíte no `master` local (`git checkout master && git pull`).
3. Atualizar `.engineering/state/CURRENT_EXECUTION_STATE.md` com o SHA do merge.
4. Gerar checkpoint `post-merge-pr39`.
5. Só então avaliar deleção do branch.

## Reversão

- Reverter o squash: `git revert -m 1 <sha_do_merge>` e abrir PR de revert.
- Alternativa de emergência: `master` anterior é `360073b`; um reset exigiria
  force-push e **não** é autorizado por política.
- Nenhum dado financeiro é migrado por este PR (sem migrations), então reverter
  não deixa schema órfão.

## Alternativa considerada (não recomendada)

**Merge commit** preservando os 11 commits: mantém granularidade, mas polui
`master` com commits de documentação intermediários e foge do padrão squash do
repositório. **Rebase merge**: reescreveria SHAs já publicados e referenciados no
ledger — evitar.

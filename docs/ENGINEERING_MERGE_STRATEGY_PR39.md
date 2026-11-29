# Estratégia de merge — PR #39

Levantado em 2026-11-29T18:20Z. Base `master`, head `fix/ai-model-contracts`.

## Estado verificado

| Item | Valor |
| --- | --- |
| Estado | `OPEN`, não-draft, `mergeable=MERGEABLE`, `mergeStateStatus=CLEAN` |
| Commits | 10 (11 após a unidade B3/KMS) |
| Arquivos | 34 (+2 arquivos do KMS e 1 doc após o push) |
| Diff | +2145 / −16 |
| CI | `test` SUCCESS, `container` SUCCESS, CodeRabbit `SKIPPED` |
| Revisão humana | **nenhuma** (`reviewDecision` vazio) |
| Proteção de `master` | **ausente** (`Branch not protected`) — sem required checks/reviews |
| Dependências/migrations | **não alteradas** (sem `requirements*`, `*.lock`, `migrations/`, `Dockerfile`) |
| Scan de segredos no diff | limpo (sem chaves AWS/GitHub/privadas) |
| Suíte local (PostgreSQL 16) | 460 passed antes do KMS; número final no ledger |

## Riscos

1. **Escopo amplo em um PR**: contratos de IA, harness de engenharia, segurança
   (WS, tenancy, cofre) e testes. Revisar tudo de uma vez é caro; o histórico de
   commits separados por unidade é o que dá rastreabilidade.
2. **Sem revisão humana e sem branch protection**: nada bloqueia tecnicamente um
   merge de código não revisado. O CI verde é a única barreira automática.
3. **Sem homologação de produção**: o PR não habilita live, autonomia, ensemble
   runtime, ordens reais nem multi-tenant. Não deve ser lido como "pronto para
   produção".
4. **KMS sem integração real**: `aws-kms` falha fechado sem `boto3`/credenciais;
   aprovar o PR não homologa o cofre.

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
Testes: 460+ passed com PostgreSQL 16 real; nenhum xfail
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
- [x] Sem alteração de dependências, migrations, Dockerfile ou compose
- [x] Sem segredos no diff
- [x] Gates de execução seguem fechados (live/autonomia/neural)
- [ ] Revisão humana registrada — **pendente** (CodeRabbit não substitui)
- [ ] Aprovação explícita do proprietário para o merge — **pendente**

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

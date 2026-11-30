# Decisão B8 — Tenancy

Data: 2026-11-29 · Responsável pela decisão: proprietário do produto (Zeta Projeto)
· Registro técnico: agente de engenharia

## Contexto verificado

- O motor de negociação é **híbrido**: regras determinísticas (tendência,
  pullback, gates de risco) combinadas com modelos (ensemble RF/XGBoost, com
  LSTM/Transformer presentes mas desabilitados). Ambos os caminhos — decisão da
  IA e ordem manual — convergem no **mesmo** `OrderManager`, `ExecutionEngine`,
  `RiskGuard`, `EquityLedger` e nas mesmas tabelas de posição/P&L.
- `account_id="default_account"` é fixo em `core/engine.py`,
  `execution/execution_engine.py`, `execution/order_manager.py`,
  `execution/oco_manager.py`, `core/manager.py` e `api/routers/operations.py`.
- `core/client_scope.py` (com `PrincipalV1`, `TenantV1`, `TenantMembershipV1`,
  `BrokerAccountV1` e migração `c3f1e2a9b7d4`) existe e é fail-closed, mas
  **nenhum** endpoint de `api/` o consome. Usuários da API (demo/env) não têm
  vínculo com `PrincipalV1`.
- Prova registrada em `tests/test_tenant_isolation_api.py`: dois principais
  distintos leem a mesma conta.

## Opções

### Opção A — Single-tenant explícito (escolhida)

Declarar o produto como uma implantação por tenant, com guarda que **recusa**
`TENANT_MODE` diferente de `single` antes do startup.

- Custo: ~20 linhas + testes; nenhum caminho de ordem alterado.
- Risco residual: usuários do mesmo deployment compartilham a conta por design;
  aceitável apenas quando pertencem ao mesmo tenant/operador.
- Não resolve multi-tenant; impede implantação insegura por acidente.

### Opção B — Vínculo JWT → tenancy agora

Mapear `iss`/`sub` do JWT para `PrincipalV1`/`TenantMembershipV1`, resolver
`BrokerAccountV1` e propagar `account_id` por toda a cadeia híbrida
(engine → order manager → OCO → risk → ledger → reconciliação → backtest).

- Custo: refatoração do caminho de execução inteiro, migração de dados
  existentes para um tenant inicial, novos gates e testes de regressão em risco,
  além de definir o que acontece com posições/ledger legados.
- Risco: alto. Introduzir dimensão de tenant no motor híbrido sem contrato
  homologado de risco/ledger pode produzir mistura de P&L entre tenants —
  exatamente o dano que o isolamento deveria evitar.
- Pré-requisitos ausentes: política de provisionamento de tenant, backfill de
  dados, definição de `account_id` por `BrokerAccountV1` e revisão humana.

## Decisão

**Opção A**, com estas condições:

1. `TENANT_MODE` aceita apenas `single`; qualquer outro valor falha na
   validação de Settings **e** em `validate_startup_configuration` (defesa em
   profundidade).
2. O contrato "todos os principais autenticados compartilham a conta da
   implantação" fica documentado e testado, para não ser confundido com
   isolamento.
3. B8 permanece aberto para multi-tenant: a Opção B exige decisão de arquitetura
   separada (provisionamento, backfill, contrato de risco) e não será
   implementada por conveniência.

## Consequências

- Deploy multi-tenant hoje é **impossível por construção**, não por disciplina
  operacional.
- Nenhum gate, limiar, risco, sizing ou permissão de ordem foi alterado.
- O teste `xfail` anterior foi substituído por testes do contrato single-tenant
  e da recusa de `multi`; não há mais falha esperada na suíte.

## Como reverter (se a Opção B for aprovada)

1. Implementar resolução `PrincipalV1` → `BrokerAccountV1` com teste de dois
   tenants reais.
2. Propagar `account_id` pela cadeia e migrar dados legados para o tenant
   inicial com relatório de reconciliação.
3. Só então relaxar o validador de `TENANT_MODE` e adicionar testes de
   isolamento por endpoint.

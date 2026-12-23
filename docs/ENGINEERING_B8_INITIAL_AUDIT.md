# ENGINEERING B8 — INITIAL AUDIT

Data: 2026-12-12 (UTC) · Sandbox Manus · branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Baseline preservado

A B7 foi encerrada como **PASSED funcional no Sandbox**, com 726 testes
aprovados, 8 skips condicionais por credenciais e 0 falhas. O lifecycle
simulado, o frontend, a ingestão pública, o ledger e a venda manual foram
exercitados. A B6 permaneceu `PARTIALLY_COMPLETED`: 0/6 modelos reais
qualificados, nenhum artefato promovido e runtime com três artefatos sintéticos
`production_eligible=false`.

A B8 começa sem reescrever B1–B7. O banco, as migrações, as rotas, o
`OrderManager`, o `RiskAI`, o `ExecutionEngine`, o registry e o frontend
continuam sendo a base.

## 2. Mapa de execução real

```
POST /order (manual) ─┐
                      ├─ OrderManager.submit
CoreEngine (AI) ──────┤   ├─ _authorized
SniperEngine (AI) ────┘   ├─ trend_alignment (AI)
CLI runtime ──────────────┤   ├─ _manual_exit_candidate (SELL manual)
                          ├─ _ensure_execution_ready (reconcile)
                          ├─ RiskAI.validate_order / validate_exit
                          ├─ pendência + confirmação
                          └─ OrderManager._execute
                               └─ ExecutionEngine.execute_order
                                    ├─ kill switch persistido
                                    ├─ OrderReconciler.submit_with_retry
                                    └─ ExchangeConnector.place_order
                                         └─ adapter (simulado/Testnet/live)
```

Não há chamada direta de `ExecutionEngine.execute_order` fora do
`OrderManager` nos caminhos de produto. `BacktestEngine` não envia ordens. O
`SniperEngine` e o `CoreEngine` usam o mesmo `OrderManager`, mas chegam a ele
com contextos diferentes.

## 3. Inventário dos gates existentes

| Gate exigido | Onde existe hoje | Cobertura | Lacuna |
| --- | --- | --- | --- |
| G1 Startup | `config.startup_validation.validate_startup_configuration`, `build_application_runtime` | Configuração e runtime | Não há resultado de gate registrado por ordem; `OrderManager` não recebe prova de startup |
| G2 Market data | `core.feed_quality`, `DataFeedSnapshot`, `decision_snapshot.build_feed_hold_observation`, `core.engine` | Feed do motor e análise | `OrderManager` aceita `price` manual sem validar idade/qualidade; não há gate no boundary de ordem |
| G3 Signal | `signal_validated`, `TrendAlignmentFilter`, `MIN_CONFIDENCE_THRESHOLD` | Parcial no AI | Booleano fornecido pelo chamador; Sniper valida sinal técnico, mas não voto de modelo |
| G4 Model approval | `ModelRegistryStore`, manifests, `EnsembleModel(require_active_registry=True)` | Carregamento de artefatos | O voto/approval não é passado ao `OrderManager`; nenhum gate de aprovação no boundary |
| G5 Model voting | `core.model_voting.aggregate_model_votes` | Determinístico no Core | Sniper não vota com modelos; relatório não é persistido na ordem |
| G6 Decision | `core.engine` e `core.sniper_engine` | Decisão e confluência | Lógica duplicada e não centralizada; `signal_validated` é confiado sem snapshot |
| G7 Risk | `RiskAI.validate_order`, `validate_exit`, `evaluate_circuit_breaker`, exposição | Bom, com ledger de período | Exposição usa `get_open_positions` legado, não prioriza `runtime_position_state`; risco é chamado em mais de um ponto |
| G8 Account/balance | `OrderManager` consulta saldo e `account_state` | Parcial | `account_id` é fixo `default_account`; usuário autenticado não é vinculado explicitamente à conta |
| G9 Order | `OrderManager._authorized`, `_ensure_execution_ready`, `live_submission_block_reason` | Parcial | Sem objeto de gate; live flag é verificada em pontos separados |
| G10 Position | `_manual_exit_candidate`, `submit_exit`, `PositionManager` | Saídas bem validadas | Não há gate único para BUY/SELL; venda sem posição cai no fluxo de entrada e pode abrir short se `ALLOW_SHORT=true` |
| G11 Kill switch | `ExecutionEngine._emergency_block_reason`, `restore_persisted_kill_state`, `TradingManager.trigger_kill_switch` | Bloqueia no envio | `OrderManager` cria pendência antes de verificar o kill switch persistido; não há auditoria do gate |
| G12 Ledger/reconciliation | `OrderReconciler.reconcile`, `_ensure_execution_ready` | Bloqueia envio | Não retorna relatório estruturado nem grava evidência por gate |

## 4. Caminhos e riscos identificados

1. **Duplicação de autorização**: `_authorized`, `_ensure_execution_ready`,
   `_circuit_breaker_reason`, `RiskAI.validate_order` e checagens do Engine
   decidem partes do mesmo fluxo sem um contrato único.
2. **Bypass de modelo no Sniper**: o Sniper usa sinal técnico e whale activity,
   mas não `aggregate_model_votes`; um BUY autônomo pode chegar ao
   `OrderManager` sem voto neural.
3. **Confiança no booleano `signal_validated`**: o `OrderManager` não recebe o
   `DecisionSnapshot`, versões de modelo ou relatório de votação; não consegue
   provar que a decisão foi autorizada pelo Core.
4. **Dados de mercado no boundary**: ordem manual com preço antigo ou fora da
   faixa pode chegar ao risco; não há timestamp/qualidade obrigatória.
5. **Exposição legada**: `RiskAI._exposure` consulta `get_open_positions`; o
   runtime usa `runtime_position_state`, que é a fonte mais recente.
6. **Conta e usuário**: a API usa `default_account` fixo. O modelo é
   single-tenant por decisão, mas falta validar explicitamente que o
   `account_id` da ordem é o account do runtime e que o principal autenticado
   tem papel de trader.
7. **Kill switch tardio**: `ExecutionEngine` bloqueia no envio, mas a pendência
   pode ser criada e o usuário pode receber token de confirmação antes do
   bloqueio persistido.
8. **Auditoria insuficiente**: há `SystemLog` e `DecisionSnapshot`, mas não um
   relatório por gate com `gate_id`, entrada, resultado, motivo e timestamp.
9. **Testes**: não existe suíte dedicada B8; os testes atuais cobrem partes do
   `OrderManager`, mas não a matriz G1–G12.

## 5. Decisão de arquitetura

Será criado **um único avaliador determinístico** em
`execution/trading_gates.py`, usado pelo `OrderManager` em entradas, saídas,
confirmação e pré-envio. O avaliador:

- recebe settings, account, contexto de mercado, saldo, posição e resultado de
  reconciliação;
- produz um relatório imutável com os 12 gates, `allowed`, `failed_gate`,
  `action` e motivos estruturados;
- grava um evento de auditoria via `SystemLog` sem expor segredos;
- não chama exchange, não altera posição e não substitui o `RiskAI`; ele
  orquestra e registra as decisões já existentes;
- é fail-closed: entrada ausente, inválida ou não verificável resulta em
  `HOLD`/rejeição.

O `CoreEngine` passará o relatório de votação e o `approved` dos modelos no
contexto. O Sniper passará um relatório de voto; enquanto não houver modelos
aprovados, o resultado será HOLD. O `ExecutionEngine` manterá o último gate de
kill switch imediatamente antes do envio, mas o `OrderManager` também verificará
o kill switch antes de criar pendência.

## 6. Critérios de aceite B8

| Critério | Verificação planejada |
| --- | --- |
| Gates no Core | `OrderManager` usa o avaliador em submit/confirm/exit/execute |
| BUY/SELL/HOLD | Testes de entrada, redução e hold determinístico |
| Dados ausentes | Preço/timestamp/qualidade inválidos rejeitados |
| Credenciais inválidas | Fonte live bloqueada e conta/usuário inválidos rejeitados |
| Risco | Limites, exposição, drawdown e ledger de período |
| Kill switch | Bloqueio antes da pendência e no envio |
| Duplicidade | Dedupe existente preservado e coberto |
| Posição/ledger | Saída limitada à posição persistida; ledger completo |
| Sem bypass | Nenhum caminho público chama `_execute` sem gate |
| Regressão | Suíte completa com PostgreSQL e skips condicionais |

## 7. Próximo passo

Implementar o avaliador e integrá-lo ao `OrderManager`, depois criar
`tests/test_b8_trading_gates.py`, rodar a regressão e só então emitir os
relatórios de implementação, matriz e evidência.

# ENGINEERING_B5_ENGINE_INVENTORY

Fase: **B5.1 — inventário do motor e auditoria de dependências**
Data: 2026-12-08 · Baseline: `master @ 649a763` (B4 no working tree, sem commit)
Escopo: somente leitura/inspeção nesta etapa; nenhum módulo foi alterado.

---

## 1. Método

- Leitura dos módulos de dados, IA, risco, execução e persistência.
- Execução dos testes focados existentes (44 passed em 4,32 s):

```bash
PYTHONPATH=.:tests python -m pytest -q \
  tests/test_execution_persistence.py tests/test_position_cycle_guards.py \
  tests/test_agent_memory_and_position.py tests/test_model_voting.py \
  tests/test_decision_snapshot_integrity.py tests/test_market_data_collector.py \
  tests/test_risk_exchange_balance.py tests/test_risk_period_kelly_contract.py
```

- Nenhuma conclusão foi baseada apenas na existência de arquivos: cada linha da
  matriz aponta o código real que a sustenta e o que falta.

---

## 2. Matriz de implementação

| Componente | Estado | Evidência / código | Lacuna principal |
| --- | --- | --- | --- |
| Ingestão de market data | **IMPLEMENTED** | `core/data_feeds.py` (`MultiTimeframeFeed`), `core/market_data_collector.py` | Falha de feed encerra o ciclo sem registrar HOLD auditável |
| Binance REST | **IMPLEMENTED** | `execution/binance_adapter.py`, host fixado por ambiente, assinatura HMAC | Nenhuma lacuna de contrato; falta evidência B5 de ordens parciais/cancelamento |
| WebSocket público | **IMPLEMENTED** | `execution/ws_foundation.py`: heartbeat, backoff, reconexão, dedupe | Reconciliação REST pós-queda não é automática no motor |
| User-data stream privado | **IMPLEMENTED (B4)** | `execution/user_data_stream.py` (`userDataStream.subscribe.signature`) | Consumo pelo motor ainda não conecta eventos a posições |
| Market Observer | **PARTIAL** | `core/flow_analysis.py`, `core/regime_detector.py`, `core/market_signals.py`, `core/microstructure.py` | Lógica distribuída; não há observador único com snapshot imutável |
| Indicadores / features | **IMPLEMENTED** | `core/feature_pipeline.py`, `ai/feature_pipeline.py`, `core/market_signals.py` | — |
| Transformer | **PARTIAL** | `ai/price_transformer_model.py`; inferência em `core/engine.py` | Não há artefato aprovado/ativo no repositório; inferência fica `insufficient_features` |
| LSTM | **PARTIAL** | `ai/price_lstm_model.py`; inferência em `core/engine.py` | Mesmo bloqueio de artefato aprovado |
| Ensemble | **PARTIAL** | `ai/ensemble_model.py`, `learning/model_registry.py` | Sem artefato `active` versionado no baseline |
| Política de votação | **IMPLEMENTED** | `core/model_voting.py`; pesos 0,30/0,30/0,40 em `Settings.ENSEMBLE_WEIGHTS` | — |
| Aprovação/versionamento de modelo | **IMPLEMENTED** | `learning/model_registry.py` (register/activate/rollback, hash) | — |
| RiskManager | **PARTIAL** | `risk/risk_ai.py` (`validate_order`, `validate_exit`, Kelly, exposição) + `core/risk_guard.py` | Não existe classe única `RiskManager`; limites estão espalhados |
| OrderManager | **IMPLEMENTED** | `execution/order_manager.py`: gates, confirmação, idempotência, reconciliação pré-envio | Saída sempre fecha 100% da posição; sem saída parcial |
| Gestão de posições | **PARTIAL** | `core/position_policy.py`, `execution/execution_engine.py` | Só registra fill integral; sem preço médio, taxas, P&L realizado, saída parcial ou recuperação pós-restart |
| Portfólio e P&L | **PARTIAL** | `database.py` (`Position`, `RuntimePositionState`, `DailyPNL`), `DatabaseManager` | Saldo é ajustado por notional sem taxa; P&L realizado não é liquidado por trade |
| Backtesting / paper | **PARTIAL** | `core/backtest_engine.py`; shadow em `core/engine.py` | Sem avaliação B5 por cenário e sem benchmark HOLD/baseline |
| Logging / observabilidade | **PARTIAL** | `core/decision_snapshot.py`, `ai_observations`, métricas Prometheus | Snapshot não guarda desfecho posterior da decisão |

Legenda: **IMPLEMENTED** = contrato presente e coberto por teste; **PARTIAL** =
caminho existe, mas falta requisito explícito da B5; **MISSING** = inexistente;
**BLOCKED** = depende de ambiente/artefato externo.

---

## 3. Duplicações e conflitos de dependência

1. **Duas persistências de posição** — `positions` (Position) e
   `runtime_position_state` são escritas em paralelo por `ExecutionEngine`, sem
   uma fonte única de verdade. Qualquer saída parcial exige reconciliar as duas.
2. **Dois conjuntos de features** — `core/feature_pipeline.py` e
   `ai/feature_pipeline.py`; o motor usa o primeiro para Transformer/LSTM. Não
   são equivalentes e precisam permanecer separados por contrato.
3. **Risco sem fachada** — `RiskAI` concentra sizing, enquanto
   `evaluate_circuit_breaker`/`evaluate_emergency_exit` vivem em `risk_guard`;
   `OrderManager` repete parte da checagem de circuito. A B5 deve preservar a
   ordem de gates, não unificar à força.
4. **Saldo contábil vs. saldo da exchange** — o motor atualiza
   `account_state.balance` por notional e ignora taxa; a exchange é a autoridade.
   Isso impede P&L realizado confiável e recuperação pós-restart.
5. **Artefatos neurais** — as classes existem, mas sem versão `active` o voto
   corretamente vira HOLD; não há dado histórico suficiente para treinar nesta
   rodada. Não será fabricado artefato.

---

## 4. Lacunas priorizadas para as próximas subfases

| Prioridade | Lacuna | Subfase | Critério de saída |
| --- | --- | --- | --- |
| P0 | Ledger de posição com preço médio, taxas, P&L realizado e saldo restante | B5.6 | Entrada, saída parcial e fechamento com valores conferidos; persistência sobrevive a restart |
| P0 | Saída parcial e fechamento idempotente | B5.5/B5.6 | `submit_exit` aceita quantidade; fill duplicado não reduz duas vezes |
| P0 | Reconciliação interna × exchange após restart | B5.6 | Divergência de quantidade é detectada e reportada, nunca “fechada” sem confirmação |
| P1 | Fill parcial registrado com a quantidade efetiva | B5.5 | Posição parcial existe e pode ser encerrada; teste dedicado |
| P1 | Falha de feed gera HOLD auditável | B5.2/B5.3 | Snapshot/observação HOLD com motivo `feed_unavailable`/`stale` |
| P1 | Evidência Testnet de submissão, ack, fill, cancelamento e reconciliação | B5.5 | Script real com `PASSED` por etapa, sem Mainnet |
| P2 | Cenários A–J determinísticos | B5.4 | Testes por regime com dados sintéticos causais e critérios explícitos |
| P2 | Métricas de performance (win rate, PF, expectância, drawdown) | B5.8 | Relatório gerado do ledger/fills, separando acurácia de lucro |

---

## 5. Restrições mantidas

- Nenhum frontend, commit, push ou deploy.
- `LIVE_TRADING_ENABLED=false`, `LIVE_KILL_SWITCH=true`,
  `SHADOW_MODE_ENABLED=true`.
- Binance Spot Testnet é o único ambiente de ordens; Mainnet não é chamada.
- RiskManager/OrderManager continuam sendo o único caminho de execução.
- Nenhum artefato de modelo ou candle será inventado.

## Atualização 2026-12-10

A lacuna de artefatos neurais foi corrigida no Sandbox: Transformer e LSTM
foram treinados por `learning/neural_training.py`, registrados `active` e
carregados pelo runtime com scaler. Os artefatos são sintéticos
(`production_eligible=false`); o Ensemble supervisionado e a elegibilidade de
produção continuam dependentes do dataset autorizado do B1. Ver
`docs/ENGINEERING_B6_NEURAL_TRAINING_START.md`.

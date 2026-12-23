# ENGINEERING B8 — GATE MATRIX

Data: 2026-12-12 (UTC) · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Contrato comum

Todos os gates são avaliados por
`execution/trading_gates.py::TradingGateEvaluator`. Cada `GateResult` contém
`gate_id`, `passed`, `status`, `reason` e `details`. O `GateReport` contém fase
(`entry`, `exit`, `pre_send`), fonte (`manual`/`ai`), símbolo, ação solicitada,
ação efetiva, `allowed`, `failed_gate`, motivos, todos os gates, validação de
risco, timestamp e erro de auditoria.

Regra de composição: **o primeiro gate que falha define `failed_gate`; qualquer
falha produz `allowed=false` e `effective_action=hold`**. Não há “quase
aprovado”, compensação entre gates ou promoção implícita.

## 2. Matriz G1–G12

| ID | Nome | Entradas obrigatórias | Regra determinística | Falha | Auditoria |
| --- | --- | --- | --- | --- | --- |
| G1 | Startup | `market_connector.is_connected`; `startup_validated` opcional | Runtime/conexão precisa estar pronto; valor explícito pode substituir a checagem | `startup_unverified` | Status e motivo no relatório |
| G2 | Market Data Integrity | `price` finito > 0; `data_quality.valid` quando presente; `quote_observed_at`/`last_timestamp` quando presente | Preço inválido bloqueia; qualidade explícita inválida bloqueia; timestamp deve estar dentro de `QUOTE_MAX_AGE_SECONDS` | `invalid_price`, `invalid_data_quality`, `invalid_timestamp`, `stale_quote` | Idade e timestamp em `details` |
| G3 | Signal Validation | `symbol`, `action` ∈ {buy,sell}, `quantity` > 0; IA: `signal_validated=true`, `trend_alignment.passed=true`, confiança ≥ threshold | Campos inválidos bloqueiam; IA sem prova de sinal ou tendência bloqueia | `invalid_order_fields`, `signal_not_validated`, `trend_alignment_missing`, `low_confidence` | Status do sinal |
| G4 | Model Approval | IA: `model_vote.approved=true`; `model_versions` com transformer/lstm/ensemble não vazios | Manual não depende de modelo; IA só passa com aprovação e versões completas | `model_vote_missing`, `model_not_approved`, `model_versions_incomplete` | Versões e aprovação |
| G5 | Model Voting | IA: `model_vote.status=ready`, ação igual à ordem, confiança ≥ threshold | Voto ausente, não pronto, HOLD/conflitante ou baixa confiança bloqueia | `vote_*`, `vote_action_mismatch`, `vote_low_confidence` | Ação/confiança do voto |
| G6 | Decision Authorization | Manual: decisão explícita; IA: `decision_snapshot` ou `model_vote` verificável | Manual é decisão explícita; IA sem evidência de decisão bloqueia | `snapshot_action_mismatch`, `decision_evidence_missing` | ID do snapshot quando houver |
| G7 | Risk Management | `RiskAI.validate_order`/`validate_exit`; saldo; account state; circuit breaker | Risco precisa retornar `valid=true`; exceção ou reprovação bloqueia; drawdown/perda diária acionam circuito | `risk_engine_missing`, `risk_exception`, `risk_rejected`, `circuit_breaker_*` | Validação de risco |
| G8 | Account and Balance | `account_id`; `TENANT_MODE=single`; `account_state`; saldo finito > 0 | Conta, tenant e saldo precisam ser verificáveis | `account_missing`, `multi_tenant_unsupported`, `account_state_missing`, `balance_invalid` | `account_id`, `tenant_mode`, saldo |
| G9 | Order Authorization | `source`, `mode`, `MANUAL_TRADING_ENABLED`, `AUTONOMOUS_TRADING_ENABLED`, Redis persistente, flags live | Manual exige modo manual e flag; IA exige modo auto, autonomia e Redis persistente; live exige três flags | `authorization_rejected` | Motivo específico |
| G10 | Position Consistency | Posição persistida por símbolo; quantidade solicitada | Venda spot sem posição bloqueia; venda acima da posição bloqueia; compra sem posição é permitida | `spot_sell_without_position`, `position_invalid`, `exit_quantity_invalid`, `oversell` | Quantidade persistida/solicitada |
| G11 | Kill Switch | `EXECUTION_EMERGENCY_DISABLE`; `ExecutionEngine._emergency_block_reason` | Qualquer kill switch ativo ou indisponível bloqueia | `kill_switch_active` | Motivo do kill switch |
| G12 | Ledger Reconciliation | Resultado do reconciler; `risk_validation.period_risk`; escrita de auditoria | Reconciliação precisa estar `ok`; ledger de período obrigatório precisa permitir; falha de auditoria bloqueia | `reconciliation_blocked`, `period_ledger_unverified`, `audit_write_failed` | Resultado e erro de auditoria |

## 3. Fases de avaliação

| Fase | Método | Gates aplicáveis | Observação |
| --- | --- | --- | --- |
| Entrada | `evaluate_entry` | G1–G12 completos | Roda antes de criar pendência de confirmação |
| Saída | `evaluate_exit` | G1, G2, G3, G7–G12; G4/G5/G6 marcados `not_applicable_exit` | Redução não exige novo voto, mas exige posição, risco e reconciliação |
| Pré-envio | `evaluate_pre_send` | G1, G2, G3, G9, G11, G12; demais marcados como verificados anteriormente | Última barreira antes de `ExecutionEngine.execute_order` |

## 4. Caminhos e cobertura

| Caminho | Passa pelo avaliador? | Evidência |
| --- | --- | --- |
| `/order` manual | Sim, `submit` | `tests/test_final_safety_gates.py`, `tests/test_b8_trading_gates.py` |
| `/order/confirm` entrada | Sim, `submit` revalidado | Testes de confirmação e duplicidade |
| `/order/confirm` saída | Sim, `submit_exit` revalidado | Testes de redução manual |
| `CoreEngine` AI | Sim, `submit` com `model_vote` | Regressão; runtime sintético bloqueado por G4 |
| `SniperEngine` AI | Sim, `submit` com voto ausente/não aprovado | G4/G5 bloqueiam até pipeline neural aprovado |
| `submit_exit` AI/manual | Sim, `evaluate_exit` + `_execute` | Testes de saída e oversell |
| `ExecutionEngine.execute_order` | Não é chamado diretamente por produto | Auditoria de código; apenas `_execute` o invoca |

## 5. Fail-closed e auditoria

- `GateReport.as_dict()` é serializável e não inclui credenciais.
- O evento `TradingGates` grava nível `INFO` para autorização e `WARNING` para
  bloqueio, com gates, motivos, ação efetiva e `failed_gate`.
- Se `create_system_log` falhar, o relatório é substituído por um relatório
  bloqueado com `audit_write_failed`; a ordem não segue.
- O `OrderManager` anexa `gate_report` à ordem, à pendência e à resposta, sem
  remover o contrato anterior de `status`, `reason` e `risk`.

## 6. Limitações declaradas

1. G4 bloqueia toda autonomia real enquanto os três artefatos não forem
   `production_eligible`; isso é intencional.
2. G2 aceita timestamp ausente em ordens manuais com preço pronto como contrato
   transitório; a B10 deve decidir se isso vira obrigatório na API.
3. O modelo é single-tenant por decisão registrada em
   `docs/ENGINEERING_DECISION_B8_TENANCY.md`; multi-tenant é recusado.
4. Testes que exigem KMS/AWS ou Binance Testnet permanecem skipped sem
   credenciais; não há simulação de sucesso externo.

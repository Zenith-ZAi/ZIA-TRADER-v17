# ENGINEERING B10 — RELATÓRIO DE INTEGRAÇÃO DO CORE

Data: 2026-12-12 (UTC) · HEAD `649a763` · Sem commit, push, deploy ou Mainnet.

## 1. Objetivo

Verificar se o código real de decisão, risco, execução, contabilidade e
modelos está efetivamente conectado ao runtime da API e ao worker, e se o
pipeline autônomo respeita os mesmos gates do caminho manual. A auditoria não
criou motores concorrentes nem duplicou lógica de decisão.

## 2. Mapa de componentes

| Camada | Componente | Responsabilidade | Evidência de integração |
| --- | --- | --- | --- |
| Entrada | `api/application.py` | Fábrica, lifespan, routers, middleware | `test_app_factory_has_isolated_state_and_preserves_route_contract` |
| Runtime | `api/application_runtime.py` | Cria `DatabaseManager` e `TradingManager` no lifespan | `test_factory_defers_runtime_creation_to_lifespan_and_uses_injected_jwt_secret` |
| Orquestração | `core/manager.py` | Cria `ExecutionEngine`, `OrderManager`, `RoboTraderUnified`, `SniperEngine` | Suítes B5/B7/B8 |
| Decisão | `core/engine.py` | Sinais, votação, aprovação, `market_context` | `tests/test_b9_ai_pipeline.py` |
| Sniper | `core/sniper_engine.py` | Voto explícito e bloqueio por G4/G5 | Testes B8/B9 |
| Votação | `core/model_voting.py` | Agregação determinística, pesos 0.30/0.30/0.40 | `tests/test_model_voting.py` |
| Aprovação | `learning/model_registry.py` | Qualificação OOS antes de `activate` | `tests/test_b9_ai_pipeline.py` |
| Gates | `execution/trading_gates.py` | G1–G12, fail-closed, auditoria | `tests/test_b8_trading_gates.py` |
| Execução | `execution/order_manager.py` | Autorização, normalização, pendência, confirmação, pré-envio | `tests/test_final_safety_gates.py` |
| Exchange | `execution/exchange_connector.py` | Simulado, Testnet, Demo, live bloqueado | `tests/test_control_plane_safety.py` |
| Risco | `risk/risk_ai.py` | Sizing, stop, take, saída | `tests/test_risk_*.py` |
| Persistência | `database_manager.py` | Conta, posições, intenções, ledger, logs | `tests/test_b5_position_ledger.py` |
| Recuperação | `core/reconciliation.py` | Reconciliação e restart | `tests/test_phase5_broker_resilience.py` |

## 3. Pipeline manual

`POST /order` exige trader autenticado, rejeita `source` diferente de
`manual`, remove `confirmed` do payload e passa `user_id` ao `OrderManager`.
O `submit` executa, nesta ordem: autorização de fonte/modo/flags; canonicalização
do símbolo; validação de ação e quantidade; exigência de `signal_validated`
apenas para IA; consulta de cotação quando necessário; normalização de
step/tick/minNotional; detecção de saída manual; consulta de saldo; risco;
`evaluate_entry`; criação de pendência deduplicada; confirmação; `_execute`
com `evaluate_pre_send`.

O token de confirmação é aleatório (`secrets.token_urlsafe(18)`), expira pelo
TTL do `OrderManager`, pertence ao usuário que criou a pendência e não pode ser
usado por outro principal. A confirmação remove o token antes de revalidar,
impedindo replay. A revalidação repete saldo, risco, circuito e reconciliação,
e a saída é reenviada por `submit_exit`, não por um caminho lateral.

## 4. Pipeline autônomo

O `RoboTraderUnified` só produz ordem autônoma quando `neural_models_ready`,
`ensemble_model.is_trained`, as três versões estão presentes e os três modelos
têm `production_eligible=true`. O relatório de aprovação é anexado ao
`market_context` como `model_vote`, com `approval`, `approved`,
`model_versions` e `model_states`.

O `OrderManager` aplica G4 e G5 antes de qualquer pendência. G4 recusa voto
ausente, `approved != true` ou conjunto de versões incompleto. G5 recusa voto
não `ready`, ação divergente da ordem, confiança abaixo do threshold ou valor
não finito. O `SniperEngine` não tem atalho: ele envia um voto explícito com
`approved=false` quando a aprovação não existe, e os gates bloqueiam.

A votação é determinística e versionada. O teste
`test_voting_buy_is_deterministic_and_versioned` confirma BUY estável; o teste
`test_voting_disagreement_returns_hold` confirma HOLD em conflito; o teste
`test_voting_missing_ensemble_never_neutralizes_missing_weight` confirma que
peso ausente não é redistribuído silenciosamente.

## 5. Gates G1–G12

| Gate | Nome | Condição de aprovação | Falha fechada |
| --- | --- | --- | --- |
| G1 | Startup | Runtime e conexão inicializados | `startup_unverified` |
| G2 | Integridade de mercado | Preço positivo, qualidade válida e cotação dentro de `QUOTE_MAX_AGE_SECONDS` quando timestamp existe | `invalid_price`, `stale_quote`, `invalid_timestamp` |
| G3 | Sinal | Símbolo/ação/quantidade válidos; IA exige `signal_validated` e tendência | `signal_not_validated`, `trend_alignment_missing` |
| G4 | Aprovação de modelo | IA exige `approved=true` e três versões | `model_not_approved`, `model_versions_incomplete` |
| G5 | Votação | Voto `ready`, ação coerente e confiança mínima | `vote_action_mismatch`, `vote_low_confidence` |
| G6 | Decisão | Manual explícita ou evidência de decisão/snapshot | `decision_evidence_missing` |
| G7 | Risco | `RiskAI.validate_order`/`validate_exit` aprovam | `risk_engine_missing`, `risk_rejected` |
| G8 | Conta e saldo | Conta única, estado persistente e saldo verificável | `account_state_missing`, `balance_invalid`, `multi_tenant_unsupported` |
| G9 | Autorização da ordem | Fonte, modo, flags, live gate e kill switch | `authorization_rejected` |
| G10 | Posição spot | SELL exige posição persistida; quantidade não excede | `spot_sell_without_position`, `oversell` |
| G11 | Kill switch | Sem kill switch ativo | `kill_switch_active` |
| G12 | Ledger/reconciliação | Reconciliação e período verificáveis; auditoria persistida | `reconciliation_blocked`, `period_ledger_unverified`, `audit_write_failed` |

O relatório é imutável (`GateReport`/`GateResult` congelados), contém fase,
fonte, símbolo, ação solicitada e efetiva, conta, gates individuais, risco,
timestamp e erro de auditoria. A ausência de qualquer verificação obrigatória
resulta em HOLD ou rejeição; o chamador não pode transformar gate ausente em
permissão.

## 6. Cenários de ciclo de vida

| Cenário | Caminho exercitado | Resultado |
| --- | --- | --- |
| BUY manual | `/order` → pendência → `/order/confirm` → `_execute` | Pendência deduplicada; gate report; execução simulada |
| BUY autônomo | Engine → voto aprovado → OrderManager → G3/G4/G5 | Permitido apenas com três modelos aprovados |
| SELL/redução | `submit_exit` → posição persistida → `evaluate_exit` → `_execute` | Redução permitida; G10 impede oversell |
| SELL sem posição | `submit_exit`/manual | Rejeitado/HOLD; short spot bloqueado |
| HOLD | Voto `hold` ou modelo não aprovado | Nenhuma ordem é criada |
| BLOCKED | Gate falha | `status=rejected`, `failed_gate` e `gate_report` |
| RECOVERY | Restart com intenção `submitted` | Reconciliação consulta exchange, não reenvia cegamente |
| POSITION | Fill parcial/posição aberta | Posição permanece consistente e sobrevive ao restart |

## 7. Evidência de testes

A matriz B10 reuniu 216 testes representativos dos caminhos acima:

| Grupo | Coletados | Resultado |
| --- | --- | --- |
| Startup | 11 | PASS |
| Autenticação/sessões/WebSocket | 24 | PASS |
| Dados de mercado | 33 | PASS |
| Decisão/gates B8 | 32 | PASS |
| Modelos B9 | 31 | PASS |
| Risco | 11 | PASS |
| Posição/ledger | 21 | PASS |
| Restart/recuperação | 21 | PASS |
| Auditoria/kill switch | 24 | PASS |
| Frontend/API | 8 | PASS |
| **Total** | **216** | **216 passed, 0 failed, 0 skipped** |

A suíte dedicada B8 tem 19 testes; a B9 tem 16; a suíte completa tem 761
passed, 8 skipped, 0 failed. Os skips são integrações reais condicionais, não
falhas funcionais.

## 8. Conclusão

A integração do Core é **PASSED em engenharia**. O pipeline manual e o
autônomo convergem para o mesmo `OrderManager` e o mesmo avaliador G1–G12. O
frontend e o worker usam o runtime real, e o banco mantém posições, intenções
e ledger de forma reconciliável. A produção financeira permanece **BLOCKED**
por ausência de modelo real qualificado e de validação operacional em VPS.

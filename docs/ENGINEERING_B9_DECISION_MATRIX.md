# ENGINEERING B9 — DECISION MATRIX

Data: 2026-12-12 (UTC) · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Entradas e saídas

| Elemento | Contrato |
| --- | --- |
| Voto | `status`, `action`, `confidence`, `version` por modelo, `scores`, `available_weight`, `model_versions` |
| Aprovação | `approved`, `model_versions`, `production_eligible`, `reasons` |
| Gate | `allowed`, `effective_action`, `failed_gate`, `reasons`, G1–G12 |
| Execução | `status`, `order`, `execution`, `gate_report` |
| Posição | `RuntimePositionState` por conta/símbolo, quantidade e preço de entrada |
| Ledger | `EquityLedger`, P&L, taxas e reconciliação |

## 2. Matriz de votação

Pesos: Transformer 0.30, LSTM 0.30, Ensemble 0.40. Cobertura mínima 1.0.

| Transformer | LSTM | Ensemble | Resultado | Status |
| --- | --- | --- | --- | --- |
| BUY 0.8 | BUY 0.7 | BUY 0.9 | BUY | `ready` |
| SELL 0.8 | SELL 0.7 | SELL 0.9 | SELL | `ready` |
| HOLD | HOLD | HOLD | HOLD | `ready`/tie |
| BUY | SELL | BUY | HOLD | `model_disagreement` |
| BUY | ausente | BUY | HOLD | `insufficient_model_coverage` |
| BUY | inválido | BUY | HOLD | `invalid_model_output` |
| BUY baixa confiança | BUY baixa | BUY baixa | HOLD | `low_confidence_hold` |
| voto duplicado | — | — | HOLD | `invalid_prediction_set` |
| pesos inválidos | — | — | HOLD | `invalid_weights` |

## 3. Matriz de decisão autônoma

| Cenário | Dados | Modelo | Risco/conta | Gate | Resultado esperado |
| --- | --- | --- | --- | --- | --- |
| A. BUY | preço/timestamp válidos, tendência OK | 3 modelos aprovados, voto BUY | saldo/conta/reconciliação OK | G1–G12 | BUY permitido |
| B. SELL | posição persistida, preço válido | não exige novo voto | risco de saída OK | G1–G12, G4/G5 N/A | redução permitida |
| C. HOLD | mercado incerto | voto HOLD/conflito/baixa confiança | irrelevante | G5 | HOLD determinístico |
| D1. BLOCKED | preço inválido/expirado | irrelevante | irrelevante | G2 | rejeitado |
| D2. BLOCKED | válidos | modelo ausente/não aprovado | irrelevante | G4 | rejeitado |
| D3. BLOCKED | válidos | aprovado | risco reprovado | G7 | rejeitado |
| D4. BLOCKED | válidos | aprovado | kill switch ativo | G11 | rejeitado |
| D5. BLOCKED | válidos | aprovado | reconciliação pendente | G12 | rejeitado |
| E. RECOVERY | timeout/duplicata/restart | irrelevante | reconciliação | G12/execução | sem ordem duplicada; estado recuperável |
| F1. POSITION | posição aberta | aprovado | redução parcial ≤ posição | G10 | redução parcial |
| F2. POSITION | posição aberta | aprovado | quantidade > posição | G10 | oversell bloqueado |
| F3. POSITION | posição zerada | aprovado | venda | G10 | venda sem posição bloqueada |

## 4. Matriz de aprovação de modelo

| Condição | `approved` | Efeito |
| --- | --- | --- |
| Transformer/LSTM carregados, Ensemble treinado, 3 versões, 3 `production_eligible=true` | true | G4 pode permitir |
| Qualquer versão ausente | false | G4 bloqueia |
| Qualquer `production_eligible=false` | false | G4 bloqueia |
| Ensemble sem registry/hash ativo | runtime rejeita artefato | G4 bloqueia |
| Drift do Ensemble ativo | HOLD | G5 bloqueia |
| Registry com métricas OOS insuficientes | `activate` recusa | modelo não fica ativo |

## 5. Matriz de recuperação

| Falha | Mecanismo | Evidência |
| --- | --- | --- |
| Timeout na submissão | `OrderReconciler.submit_with_retry` e `client_order_id` | testes de resiliência |
| Resposta duplicada | idempotência por `client_order_id` | testes de persistência |
| Execução parcial | posição remanescente/`partial` | `ExecutionEngine` e testes |
| Restart | `RuntimePositionState`/ledger persistentes | testes de persistência |
| Reconciliação incompleta | G12 bloqueia novo envio | teste B8 |
| Audit log indisponível | G12 bloqueia | teste B8 |

## 6. Veredito por dimensão

| Dimensão | Estado |
| --- | --- |
| Contrato de inferência | PASS |
| Registry/versionamento | PASS |
| Aprovação/revogação | PASS (engenharia) |
| Votação determinística | PASS |
| BUY/SELL/HOLD | PASS em simulação |
| BLOCKED | PASS |
| RECOVERY | PASS nos testes de resiliência existentes |
| POSITION | PASS |
| Qualificação real de modelo | BLOCKED (0/6) |
| Elegibilidade de produção | BLOCKED |

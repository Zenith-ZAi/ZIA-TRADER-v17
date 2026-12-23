# ENGINEERING B9 — AI INTEGRATION REPORT

Data: 2026-12-12 (UTC) · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. O que foi integrado

A B9 conectou a aprovação de modelos ao mesmo boundary de ordem criado na B8.
O fluxo autônomo agora é:

```
Market Data
  → Feature Engineering
  → Transformer/LSTM/Ensemble inference
  → aggregate_model_votes
  → signal/decision context
  → RiskAI
  → TradingGateEvaluator G1–G12 (G4/G5 exigem aprovação)
  → OrderManager
  → ExecutionEngine
  → exchange simulada
  → RuntimePositionState / EquityLedger
  → SystemLog / DecisionSnapshot
```

O `CoreEngine` passou a publicar no `market_context`:

- `model_vote` com ação, confiança, status, scores, versões e modelos ativos;
- `approval` com `approved`, `model_versions`, `production_eligible` e motivos;
- os campos derivados `approved` e `model_versions`, consumidos por G4.

O `SniperEngine` deixou de ser um bypass: ele envia um voto
`status=unavailable`, `action=hold`, `approved=false`; G4/G5 bloqueiam a entrada
até existir pipeline neural aprovado.

## 2. Contrato de aprovação

`RoboTraderUnified._model_approval_report()` aprova somente quando:

1. Transformer e LSTM foram carregados com manifesto e registry ativos;
2. o Ensemble está treinado e carregado com registry/hash correspondentes;
3. as versões dos três modelos estão presentes;
4. os três artefatos têm `production_eligible=true`.

Um modelo apenas carregado, sintético ou sem versão não é aprovado. O runtime
sintético atual retorna `approved=false` e explica o motivo; G4 transforma isso
em HOLD, não em exceção silenciosa.

## 3. Registry e promoção

`ModelRegistryStore.activate` agora relê o relatório OOS armazenado e recusa:

- candidato sem `validation`/`test`;
- acurácia abaixo do threshold registrado;
- retorno líquido não positivo;
- MSE pior que o preditor trivial, quando a métrica existe;
- overfitting sinalizado.

A ativação continua atômica e serializada por linha/advisory lock; rollback
marca a versão degradada como `drift_hold` e restaura a versão comprovada. O
teste de concorrência PostgreSQL foi preservado e continua passando.

## 4. Votação

`aggregate_model_votes` permanece determinística e fail-closed:

- pesos devem cobrir exatamente Transformer/LSTM/Ensemble e somar 1;
- modelo ausente não é neutralizado; cobertura mínima 1.0 exige os três;
- voto duplicado, modelo desconhecido, output inválido ou versão vazia → HOLD;
- BUY e SELL simultâneos → HOLD (`model_disagreement`);
- empate ou score zero → HOLD;
- confiança abaixo do threshold operacional → HOLD.

O engine passa `minimum_available_weight=1.0`, portanto não há fallback
silencioso quando um modelo está indisponível.

## 5. Cenários autônomos

| Cenário | Condição | Resultado B9 |
| --- | --- | --- |
| A. BUY | voto aprovado BUY, tendência OK, risco/conta/reconciliação OK | `evaluate_entry` permite e ação efetiva é `buy` |
| B. SELL | posição persistida, quantidade ≤ posição | `evaluate_exit` permite redução sem novo voto |
| C. HOLD | voto HOLD, conflito, cobertura insuficiente ou baixa confiança | `effective_action=hold`, sem ordem |
| D. BLOCKED | modelo não aprovado, dados inválidos, risco/conta/kill switch | `allowed=false`, `failed_gate` explícito |
| E. RECOVERY | timeout/duplicata/restart do exchange simulado | Testes de resiliência e persistência passam; nenhuma ordem duplicada |
| F. POSITION | posição aberta, redução parcial e fechamento | `RuntimePositionState` e ledger permanecem consistentes |

Os cenários A–D e F usam o avaliador real; E usa os testes existentes de
`OrderReconciler`/`ExecutionEngine` e a suíte de resiliência, sem exchange real.

## 6. Decision Snapshot

O Core continua criando `DecisionSnapshot` com contexto de mercado, features,
voto, risco e gate. A B9 não alterou o schema; o `model_vote` agora inclui
aprovação e versões, permitindo reconstruir por que uma entrada foi permitida ou
bloqueada. O `SystemLog` do avaliador registra G1–G12 por tentativa.

## 7. Segurança

- Nenhum segredo é incluído no relatório de gate ou no snapshot.
- O endpoint público `/order` continua aceitando apenas `source=manual`.
- Ordens AI continuam internas ao Core/Sniper e passam pelo mesmo `OrderManager`.
- `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`, `LIVE_KILL_SWITCH=true`,
  `NEURAL_MODELS_ENABLED=false` e `AUTO_START_ENGINES=false` permanecem.
- Nenhum artefato sintético foi promovido; nenhuma credencial foi criada.

## 8. Limitações

- Não houve treino novo nesta fase; a B6 já executou os 6 candidatos com dados
  B1 e orçamento curto. Repetir o mesmo treino sem nova hipótese não acrescentaria
  evidência.
- Não há modelo real `production_eligible`; autonomia financeira permanece
  BLOCKED.
- A validação de recovery usa falhas simuladas e persistência local/PostgreSQL;
  não substitui caos de rede em VPS.
- A aprovação do registry depende da integridade do produtor de métricas; o
  registry não recalcula inferência.

## 9. Veredito

**Integração AI: PASSED como engenharia.** O pipeline é determinístico,
versionado, auditável e fail-closed. **Elegibilidade autônoma de produção:
BLOCKED** até um modelo real passar por treino/validação/promoção e proveniência
certificada.

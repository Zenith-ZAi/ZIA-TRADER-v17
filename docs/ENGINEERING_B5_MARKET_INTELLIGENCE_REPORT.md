# ENGINEERING_B5_MARKET_INTELLIGENCE_REPORT

Data: 2026-12-09 (UTC) · Fase B5.2/B5.3/B5.4 · sem Mainnet.

## 1. Ingestão e validação de market data

| Requisito | Status | Evidência |
| --- | --- | --- |
| WebSocket com reconexão e backoff | PASSED | `execution/ws_foundation.py`; `test_websocket_interruption_reconnects_then_fails_without_fabricating_events` |
| Estatísticas de conexão | PASSED | `StreamStats.connection_attempts` |
| Dados ausentes/insuficientes ⇒ HOLD | PASSED | `test_insufficient_data_is_bad_data_hold` |
| Dados inválidos/não finitos ⇒ HOLD | PASSED | validação de features; cenário de baixa liquidez |
| Dados obsoletos ⇒ HOLD | PASSED | `build_feed_hold_observation` + snapshot `blocked` |
| Timeout de API não cria posição | PASSED | `test_exchange_api_timeout_does_not_create_position` |
| Sem uso de informação futura | PASSED | features usam janela histórica `tail(1)`; cenários sem lookahead |

## 2. Decisão e auditoria

- `core/decision_snapshot.py` registra observação de IA e snapshot com
  `blocked=true` quando o feed falha/está obsoleto; `test_engine_persists_feed_hold_observation_and_snapshot` prova a persistência.
- `test_engine_does_not_record_feed_hold_when_shadow_disabled` garante que o
  registro só ocorre no modo shadow habilitado.
- Pesos contratuais: Transformer **0,30**, LSTM **0,30**, Ensemble **0,40**.
  Os pesos foram exercitados com inferência dos três modelos ativos.
- Artefatos ativos no runtime: Transformer `transformer-25609ee…` (acurácia
  direcional 0,6272 val / 0,6028 teste) e LSTM `lstm-25609ee…` (0,6655 val /
  0,6585 teste), ambos com retorno líquido positivo após 15 bps e scaler de 10
  dimensões; Ensemble `ensemble-25609ee…` (0,6246 val / 0,5768 teste, retorno
  líquido +0,4302 val / +0,2667 teste). Evidência:
  `docs/evidence/b5_neural_activation.json` e `b5_neural_runtime_check.json`.
- **Limite real**: os artefatos são sintéticos (`production_eligible=false`);
  provam determinismo/wiring, não edge de mercado. O motor exige cobertura
  integral de 1,0; se qualquer um dos três artefatos faltar/for inválido,
  retorna HOLD em vez de fabricar direção.

## 3. Cenários de mercado (B5.4)

Arquivo: `tests/test_b5_market_scenarios.py` — 11 testes, todos PASSED.

| Cenário | Comportamento esperado | Status |
| --- | --- | --- |
| Alta forte | BUY com confirmação de confiança | PASSED |
| Baixa forte | SELL com evidência | PASSED |
| Lateral | HOLD | PASSED |
| Volatilidade alta | bloqueia entrada mesmo com direção | PASSED |
| Movimento súbito | resultado finito e direcional, sem explosão | PASSED |
| Falso rompimento | não dispara entrada | PASSED |
| Reversão confirmada | inverte direção | PASSED |
| Dados insuficientes | HOLD `bad_data` | PASSED |
| Baixa liquidez | não força entrada | PASSED |
| Interrupção WS | reconecta; sem eventos fabricados | PASSED |
| Timeout de API | nenhuma posição criada | PASSED |

## 4. Regimes e timeframe

A classificação por regime/timeframe **não foi medida** nesta fase: a amostra
Testnet tem 1 trade e não há dataset autorizado para backtest. Status:
`NOT IMPLEMENTED (amostra/dados insuficientes)` — não confundir com falha de
código. Nenhuma alegação de acurácia preditiva ou lucratividade é feita.

## 5. Veredito

Market data e HOLD auditável: **PASSED em testes determinísticos**.
Modelos neurais de runtime: **PASSED com artefatos ativos sintéticos**.
Edge de mercado e elegibilidade de produção: **NÃO COMPROVADOS** — dependem do
dataset autorizado do B1 e da fase B6.

# ENGINEERING B7 — TRADING LIFECYCLE REPORT

Data: 2026-12-11 · Sandbox Manus · exchange simulada · sem ordem real.

## 1. Contexto consolidado

A B5 entregou o motor de decisão, o ledger de posições, o risco por período e o
kill switch. A B6 entregou o pipeline de treino real e reprovou todos os
candidatos. A B7 precisava provar que essas peças, mais a autenticação e a
interface, formam um lifecycle executável — não apenas unidades isoladas.

O lifecycle foi exercitado com runtime real, `SimulatedExchangeAdapter`,
SQLite temporário, Redis real e flags de teste. A exchange simulada tinha saldo
`{"USDT": 10000, "BTC": 0.5}`; a ordem usou `price=40000` e quantidade `0.075`
BTC para ficar abaixo do saldo disponível.

## 2. Fluxo validado

```
Market data
  → análise core (/core/analyze)
  → votação de modelos (fail-closed)
  → Decision Snapshot
  → RiskManager (período/limites)
  → OrderManager.submit (pendência)
  → confirmação explícita
  → OrderManager.confirm / _execute
  → exchange simulada (fill)
  → Position persistida
  → Ledger/equity
  → Audit/logs
```

### 2.1 Market data

O harness começou com candles simulados válidos para a análise e, em paralelo,
executou uma ingestão pública real da Binance. O provider `binance_public`
recebeu 19 candles BTC/USDT 1h entre `2026-12-10T08:00Z` e `2026-12-11T02:00Z`
e persistiu 19 linhas em `market_candles`. O feed público não substituiu o
dataset B1; foi um probe operacional separado.

### 2.2 Análise e decisão

`/core/analyze` retornou:

| Campo | Valor |
| --- | --- |
| Ação | `hold` |
| Confiança | 0,5553632388 |
| Status | `rejected` |
| Qualidade | `valid=true` |
| Barras | 249 |
| Cobertura | 1,0 |
| Candles ausentes | 0 |
| Último candle | `2026-12-11T02:00:00Z` |
| Idade | 5.324 s (limite 10.800 s) |

A votação de modelos foi executada sem modelos aprovados e retornou HOLD com
confiança 0 e status `no_ready_models`, razão “nenhum modelo ativo/aprovado”.
Isso é o comportamento fail-closed esperado: ausência de modelo não vira BUY.

### 2.3 Risco

A ordem BUY pendente continha `period_risk` com três verificações:

| Período | Perda | Limite | Status |
| --- | ---: | ---: | --- |
| Diário | 0,0 | 0,05 | within_limits |
| Semanal | 0,0 | 0,10 | within_limits |
| Mensal | 0,0 | 0,15 | within_limits |

O risco projetado era 600 USDT (2% de 30.000 USDT de noção projetada), com
stop em 39.200 e take profit em 42.000. O Adaptive Kelly ficou
`unverified_or_missing_source`, portanto desabilitado.

## 3. Cenários executados

| Cenário | Resultado | Detalhe |
| --- | --- | --- |
| Runtime inicia | PASSED | 3.487 ms |
| Exchange simulada conecta | PASSED | modo `simulated` |
| Redis responde | PASSED | backend persistente |
| Login | PASSED | token emitido |
| Status sem token | PASSED | HTTP 401 |
| Health | PASSED | exchange conectada, live=false |
| Status autenticado | PASSED | saldo 10.000 |
| Mercado | PASSED | contrato simulado |
| Ingestão pública | PASSED | 19 candles persistidos |
| Análise core | PASSED | HOLD, dados válidos |
| Votação sem modelo | PASSED | HOLD fail-closed |
| Logs | PASSED | HTTP 200 |
| Quantidade inválida | PASSED | HTTP 400 |
| BUY sem confirmação | PASSED | `pending_confirmation` |
| BUY duplicado | PASSED | `deduplicated=true` |
| BUY confirmado | PASSED | fill 0,075 @ 40.019,9262 |
| Posição persistida | PASSED | 0,075 BTC |
| Confirmação desconhecida | PASSED | HTTP 400 |
| Restart | PASSED | posição antes=1, depois=1 |
| SELL manual pendente | PASSED | `kind="exit"` |
| SELL confirmado | PASSED | redução de 0,075 @ 39.985,2408 |
| Ledger após fechamento | PASSED | `complete=true` |
| Status final | PASSED | nenhuma posição aberta |

### 3.1 Execuções

| Evento | Ordem | Preço | Quantidade | Taxa |
| --- | --- | ---: | ---: | ---: |
| Compra | `sim_1796959724.480568_9195` | 40.019,9262 | 0,075 | 3,001494 USDT |
| Venda | `sim_1796959725.150249_6741` | 39.985,2408 | 0,075 | 2,998893 USDT |

A venda foi criada como pendência de saída, não como nova entrada. O
`OrderManager` validou a posição persistida e encaminhou a redução ao mesmo
`_execute`, sem rota alternativa. O resultado final foi posição zerada e ledger
consistente.

## 4. Falhas e proteções

| Proteção | Evidência |
| --- | --- |
| Quantidade inválida não cria ordem | HTTP 400 |
| Token de confirmação inexistente é recusado | HTTP 400 |
| Ordem repetida é deduplicada | `deduplicated=true` |
| Status exige autenticação | 401 |
| Modelo ausente não gera BUY | HOLD `no_ready_models` |
| Live continua desligado | `live_trading_enabled=false` |
| Kill switch continua ativo | `live_kill_switch=true` |
| Shadow mode ativo | `shadow_mode_enabled=true` |
| Venda manual só com flag e modo manual | teste autorizado/bloqueado |
| Posição sobrevive a restart | contagem antes/depois |
| Ledger fecha completo | `complete=true` |

## 5. O que não foi exercitado

- fill parcial real e cancelamento real na exchange;
- rejeição real da exchange por saldo insuficiente;
- desconexão de rede durante o fill;
- concorrência de múltiplas ordens em paralelo;
- Testnet/Mainnet nesta execução;
- inferência neural real promovida.

Esses cenários têm cobertura unitária/integração em fases anteriores ou são
explicitamente limitados pela B7. Nenhum foi declarado aprovado sem execução.

## 6. Conclusão

O lifecycle funcional **PASSED** no Sandbox: mercado, análise, votação
fail-closed, risco, ordem pendente, confirmação, fill simulado, posição,
restart, saída manual, ledger e auditoria foram encadeados com código real. O
fluxo não abre caminho para Mainnet e mantém o backend como autoridade.

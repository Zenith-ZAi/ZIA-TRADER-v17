# ZIA-TRADER-v17 — Relatório de validação integrada B17

**Data:** 22 de dezembro de 2026. **Base Git:** `649a763bd8b4c92953850e6cc34e04c7e94fc566`. **Entrega:** B17.4 e fechamento das unidades finais B17.3/B17.5. **Ambiente:** Manus Sandbox, dados reais históricos locais e execução financeira estritamente simulada. **Produção: BLOCKED.**

## 1. Resultado e limites da declaração

A engenharia B17 foi validada no escopo lógico do Sandbox: certificação de dados históricos, divisão cronológica, replay causal, pré-decisão de vela/mercado/modelos, Gates reais, OrderManager, broker virtual, ledger persistente, idempotência, fills parciais, taxas, reconciliação e métricas por categoria. Isso **não qualifica o sistema para produção**, não aprova modelos, não comprova lucratividade e não substitui treinamento/soak/latência/backup em VPS.

A evidência histórica é **desfavorável**. O backtest técnico estrutural teve retornos simulados negativos em todos os seis splits. Não houve ajuste de pesos, promoção, calibração, escolha de parâmetros com o teste ou filtro para tornar os números melhores. Os resultados permanecem como evidência de engenharia e limitação de estratégia.

## 2. O que já estava consolidado e foi preservado

B17.1 entregou a matriz de auditoria integrada. B17.2 entregou features refinadas causais v3, traces BUY/SELL/HOLD/BLOCKED, snapshots com contexto anterior, endpoints autenticados somente leitura e validação controlada de 15 cenários. Seus **9 testes B17.2** permanecem na regressão consolidada.

A votação aprovada, pesos, contratos de modelos v2, G1–G12, adapters live, broker virtual, ledger B13, reconciliação B4/B11 e fluxo B14/B15/B16 não foram substituídos. O backend continua sendo a autoridade de autorização; reconhecimento de vela não autoriza ordens e confiança não é probabilidade calibrada.

## 3. Implementação final e arquivos reutilizados

Novos arquivos desta unidade:

- `core/strategy_validation.py`: leitura local certificada por manifesto SHA256 canônico e hash de transporte separado; splits 60/20/20, purge/embargo de três barras, horizonte de rótulo três, deep copy e ausência de sobreposição; auditoria de replay por prefixo fechado, sem preenchimento inventado de gaps.
- `core/performance_evidence.py`: distribuição de decisões, win rate, falso sinal, expectancy líquido, profit factor com indefinição explícita, drawdown, retorno simulado, taxas, regime, latência computacional e categorias incompatíveis recusadas na agregação.
- `core/integration_pipeline.py`: pré-decisão conjunta de sinal técnico, inteligência B15 e autorização B16 sobre prefixo fechado. Barra aberta/futura, UTC inválido, frescor, voto inválido, confiança insuficiente, versões ausentes, contradição de vela e modelos não aprovados resultam em HOLD/BLOCKED. O resultado não declara `execution_authorized`; o OrderManager/Gates precisam aprovar novamente.
- `tests/test_b17_3_strategy_validation.py` (9 testes), `tests/test_b17_4_integrated_pipeline.py` (11 testes), `tests/test_b17_5_performance_evidence.py` (9 testes).
- `scripts/sandbox/b17_final_evidence.py`: seis avaliações reais fixas por símbolo/split, sem rede, sem DB de execução, sem ordens e sem alteração de pesos.

`core/backtest_engine.py` recebeu apenas auditoria aditiva: contadores de decisões, candidatos, regime e status dos sinais, mais metadados de regime no trade. Nenhuma condição de entrada/saída, threshold, peso ou ordenação causal mudou. Não há mudança de schema neural.

Reutilizados: `MarketSignalCache`, B15 `analyze_candles`, `aggregate_model_votes`, `TradingGateEvaluator`, `OrderManager`, `RiskAI` (testado fail-closed), `SimulatedExecutionBroker`, `ExecutionEngine`, `PositionManager`, `DatabaseManager`, `OrderReconciler`, `load_ohlcv_csv` e harness B14. Não foram duplicados esses contratos.

## 4. Dados reais e validação B17.3

Fontes locais autorizadas já presentes no projeto, sem chamada externa nova: arquivos consolidados BTCUSDT e ETHUSDT 1h de janeiro/2022 a novembro/2025, **34.319 barras por símbolo**, um gap cada, UTC, sem duplicatas, valores OHLCV válidos e cobertura aproximadamente 99,9971%. O manifesto não lista meses ausentes.

SHA256 canônico BTC: `ea0a3382086f8fba9d734a24073ebef0f7199cce1a4393691fbfdfeea6a10766`. O SHA do arquivo gzip de transporte é distinto e registrado separadamente, evitando confundir recompressão legítima com alteração do dataset. Arquivos adulterados, manifesto ausente/fora do root, contagem de barras divergente, contagem de gaps divergente e símbolo sem SHA foram recusados.

Splits efetivos por símbolo: **20.588 / 6.861 / 6.864 barras** (treino/validação/teste). Seis barras são purgadas ao todo, três em cada fronteira. O intervalo de embargo medido é de quatro horas por fronteira, acima das três barras de purge; gaps reais permanecem não preenchidos. Nenhum modelo foi ajustado ou promovido usando treino/validação/teste nesta unidade.

O replay causal de 120 barras por split passou nos seis splits, com features finitas, fechamento temporal correto e `future_candles_used=false`, `orders_sent=0` e spread explicitamente indisponível, sem inventar livro.

## 5. Pipeline integrado B17.4

O teste real usa o prefixo BTC de 300 barras terminando em 14/07/2023 00:00 UTC, fechado em 16/07/2023 01:00 UTC; sinal técnico e inteligência B15 convergem para BUY. O voto dos três modelos é um **test double controlado e rotulado**, não inferência de modelo real aprovado. Sem o rótulo explícito, mesmo um voto controlado com `approved=true` é bloqueado pela política de produção. Um voto B16 real não pronto/desaprovado permanece HOLD/BLOCKED.

O fluxo validado executa sinal do prefixo fechado → evidência de vela e modelo → snapshot SHA determinístico → Gates reais G1–G12 → OrderManager → broker virtual → ledger persistente → reconciliação. A execução real/simulada do broker foi marcada `simulated=true`. O teste de modelo desaprovado foi isolado em novo harness e rejeitado em **G4 (model_approval)** antes de qualquer ordem.

Cobertura de lifecycle:

1. Reuso idêntico de intenção não duplica ordens, eventos, taxas, saldo ou quantidade no ledger.
2. Duas execuções de venda parciais, cada uma com evento de fill enviado duas vezes, somam exatamente 0,01 BTC sem duplicar quantidade; a segunda ingestão do mesmo evento é idempotente.
3. Fills parciais e de fechamento incluem comissão de entrada/saída; PnL realizado e total líquido conferem com aritmética independente; PnL aberto é zero após fechamento.
4. Reconstrução de `ExecutionEngine` e `OrderManager` com o mesmo banco preserva PnL e não reabre posição; reconciliação de saldo retorna `ok`.
5. Falha de risco, feed desconectado e saldo insuficiente não geram ledger/execução/histórico nem ordem no broker.
6. `RiskAI` real, sem substituições, bloqueia entradas quando o ledger diário/semanal/mensal verificado está indisponível; `_verified_trade_returns` e `get_verified_trade_returns` continuam sem histórico verificado e não ativam Kelly automaticamente.

**Exceção explícita:** as execuções repetidas do E2E usam `ControlledRisk` do harness B14 como test double de risco, pois não existe ledger verificado de perdas neste cenário. Isso não foi apresentado como qualificação de produção, nem como bypass. O mesmo harness usa cache em memória explicitamente identificado; a persistência financeira testada é SQLite real do projeto. Limites reais de saldo/exposição e contrato de períodos/Kelly já têm testes próprios no projeto; esta unidade confirmou o caminho real fail-closed, não uma aprovação de Kelly com dados verificados.

## 6. Performance B17.5 — histórico real, sem declaração de lucro

Configuração comum fixa: capital inicial 10.000, sem refit, ensemble desligado, pullback desligado, memória de padrões desligada, contexto refinado causal habilitado, risco por trade e exposição existentes, confiança mínima 0,55, volatilidade máxima 1,0, comissão de backtest 0,001 por lado **mais** comissão de fricção 0,0005, spread simulado 0,01, tick 0,01, seed 42 e latência de sleep desligada. Execução no próximo open disponível. Não são custos de livro medido.

| Símbolo/split | Retorno simulado | Drawdown máximo | Win rate | Falso sinal | Expectancy líquida | Profit factor | Taxas simuladas |
|---|---:|---:|---:|---:|---:|---:|---:|
| BTC treino | -22,3111% | -22,4088% | 31,4675% | 68,5325% | -1,6877 | 0,8207 | 3.485,11 |
| BTC validação | -12,6552% | -13,2050% | 30,7512% | 69,2488% | -2,9707 | 0,6938 | 1.213,99 |
| BTC teste | -8,3027% | -10,5392% | 29,5812% | 70,4188% | -2,1735 | 0,7477 | 1.110,61 |
| ETH treino | -12,7679% | -17,0366% | 32,1705% | 67,8295% | -0,8248 | 0,9283 | 4.575,79 |
| ETH validação | -12,4042% | -15,7064% | 30,4878% | 69,5122% | -2,5212 | 0,7876 | 1.430,66 |
| ETH teste | -5,1043% | -10,1115% | 33,3938% | 66,6062% | -0,9264 | 0,9261 | 1.662,82 |

Totais: **68.416 decisões avaliadas**, 21.005 BUY, 20.494 SELL, 26.917 HOLD, zero BLOCKED nesta camada estrutural; **42.151 candidatos direcionais**, **4.721 trades direcionais encerrados**, 1.492 positivos e 3.229 não positivos. Win rate agregado 31,6035%; falso sinal 68,3965%. Profit factor agregado: **0,85415845** (lucro bruto 43.073,73; perda bruta 50.428,27). A soma dos P&L dos replays independentes é negativa; ela não é retorno composto de uma única conta e não deve ser usada como expectativa futura. Profit factor agregado e gross profit/loss são derivados dos totais reais de cada split.

Definições explícitas: falso sinal = trades encerrados com P&L líquido **não positivo**, dividido pelo total de trades encerrados, incluindo taxas; HOLD não é falso trade. Win rate = P&L líquido positivo/total. Expectancy = P&L líquido somado/total de trades, não probabilidade. PF = lucro positivo/valor absoluto das perdas; sem perdas, o resultado é `null` com flag de PF ilimitado, nunca `Infinity` em JSON.

Os dados têm efeito por regime, com resultados negativos principalmente em transição; performance por regime é reportada separadamente, sem inferir um desempenho positivo no regime lateral que não executou trades. Os resultados desfavoráveis **não autorizam** ajustar pesos automaticamente, declarar edge estatístico ou remover a evidência.

### Separação obrigatória de categorias

- `historical_market_replay`: os seis backtests técnicos estruturais acima. Não são desempenho de modelo completo B15/B16, pois o ensemble real está desligado e a inteligência de vela/modelos não é aplicada a todo o histórico nesta execução. Os campos de gate de risco/modelo ficam nulos/não avaliados, não inventados.
- `synthetic_controlled`: harness/prefixos controlados usados para provar decisões e lifecycle, nunca apresentados como retorno histórico nem como execução Testnet.
- `live_market_data_simulated_execution`: sem execução contínua ao vivo nesta unidade; não reportado como validado operacionalmente.
- `testnet_authorized_execution`: nenhuma nova chamada Testnet nesta unidade; sem retorno/PnL reportado.

A agregação recusa misturar categorias. O P&L do E2E controlado não foi adicionado ao P&L histórico. Nenhum número desta seção é declaração de lucratividade, probabilidade de sucesso ou autorização para capital real.

## 7. Evidência e reprodutibilidade

Pasta principal: `docs/evidence/b17_final/`:

- `strategy_validation.json`: SHA/proveniência, splits, quality e seis replays causais.
- `real_market_backtests.json`: execuções, duração, custos e progresso final.
- `performance_evidence.json`: métricas por símbolo/split/categoria e agregado permitido dentro da categoria histórica.
- `final_status.json`: status final, tempos e bloqueios produtivos.
- `regression/`: logs e XML da suíte completa, regressão focada, PostgreSQL isolado e execução histórica.

Execução: `.venv/bin/python scripts/sandbox/b17_final_evidence.py`. Não há chamadas de rede, geração de credencial, Mainnet, deploy, commit ou push nesta unidade. `--max-bars` existe apenas para smoke explícito e não produz qualificação final.

## 8. Bloqueios remanescentes

Produção permanece **BLOCKED** até aprovação verificável de modelos reais, treinamento/validação pesada no VPS, histórico verificado de perdas/retornos para períodos e Kelly, execução Testnet autorizada e supervisionada, teste de estabilidade/soak, medição de latência operacional real, backup/restore e reconciliação com dados externos, além de autorização expressa de produção. Resultados negativos de estratégia exigem investigação posterior e decisão explícita, não ajustes automáticos de pesos ou remoção de requisitos.

Limitações declaradas: o backend é a autoridade de ordens; os padrões geométricos avançados (double top, triângulo, ombro-cabeça-ombro, cunhas etc.) continuam ausentes; features neurais canônicas continuam no contrato de dez colunas, com contexto B15 separado; spread/liquidez não foram medidos no book histórico; latência de replay não é latência da exchange. Nenhuma requisição externa pesada foi tratada como validada neste Sandbox.

## 9. Regressão final executada sobre o código entregue

Regressão consolidada B17.2/B17.3/B17.4/B17.5/B14: **58 passed, 0 failed** em 29,55 s. B17.3 isolada: **9 passed**; B17.4 isolada: **11 passed**; B17.5 isolada: **9 passed**; B17.2 preservada: **9 passed**.

Suíte completa: **903 passed, 0 failed, 3 skipped, 1 deselected**, 170,99 s, com PostgreSQL e Redis locais. O arquivo opt-in `tests/test_b4_real_integrations.py` contém cinco testes deliberadamente ignorados; nenhum foi aprovado por inferência. O teste PostgreSQL B16 `test_real_postgresql_pagination_provenance_and_isolation` foi excluído da suíte e executado isoladamente: **1 passed, 0 failed**, 5,08 s.

Descoberta final: **907 testes**, 906 selecionados após exclusão PostgreSQL, 905 na seleção com arquivo opt-in ignorado; os 903 executados aprovados mais três skips externos compõem os 906. Skips externos são dois KMS e um Testnet user-data-stream, não aprovações. O agregado do arquivo B16 não deve ser usado para inventar inventário nominal; o XML e log de descoberta final desta unidade estão em `regression/`.

A última execução histórica corrigiu a definição de falso sinal para incluir empates não positivos e gerou profit factor agregado de 0,85415845 a partir de gross profit/loss reais, sem alterar estratégia, custos ou pesos. Evidência de contagem final: `docs/evidence/b17_final/validation_results.json`; `final_status.json` contém também os resultados da regressão. Nenhum commit/push/deploy ou ordem real/Testnet foi realizado.

# B17.1 — continuidade da auditoria

Data: 2026-12-22, início 14:26Z. Entrada B16 consolidada: 858 passed/0 failed/8 skipped/2 deselected, PostgreSQL incluído; E2E Chromium aprovado. HEAD649a763, branch master, working tree B4–B16 sem commit/push/deploy. Sem novas APIs/ordens.

Escopo aprovado pelo usuário: iniciar e executar B17.1, auditoria B15/core após B16. Não iniciar B17.2 ou integração/alteração de decisão nesta unidade.

Achados iniciais verificados no código:
- `core/candle_analysis.analyze_candles` ligado somente à rota `/market/candles/analysis` e testes B15/B16; não é chamado pelo `core/engine` de trading. Padrões B15 são doji, martelo, estrela cadente, engulfing e rompimento com wick; todos `directional=false, requires_confirmation=true`.
- `ai/feature_pipeline.build_feature_frame` é canônico, 10 features (`ohlcv_features_v2`), reutilizado pela análise B15 e `core/feature_pipeline.FeaturePipeline` do engine.
- `core/engine.py:503` usa MarketRegimeDetector; `core/engine.py:592–594` usa PatternMemory/assinatura de mercado; não duplicar.
- `core/engine.py:533–605` calcula sinal com `calculate_market_signal`, multi-timeframe, pullback, event guard, news gate, pre-market e votos de modelos. News sentiment/trend alimentam sinal e contexto; fresh_news filtra publicações antigas/futuras.
- `core/engine.py:621–723` integra volume risk, custo, microestrutura, trend alignment, risco; shadow observations/snapshots em733–813 preservam features, regime, votação, contexto e razão de risco.
- Regime multiplier é apenas logado em504; verificar se consumido no trend_alignment ou sizing (achado preliminar implementado-não-consumido).
- Testes existentes: tests/test_analysis_readonly_safety.py valida ausência de histórico secundário e offline news (entry_allowed=false), regime bad_data com valores finitos; tests/test_b14_integration.py cobre lifecycle virtual, votação/desacordo, Gates, ledger, API/WS. Reutilizar sem reescrever.

Próximo: inspecionar indicadores/regime/support-resistance/sentiment no core, mapear integrado/desconectado/mock/lacunas, adicionar testes auditáveis de conexão sem mudar comportamento, relatório final.

## Achados de código consolidados — 14:27Z

| Área | Estado verificado | Evidência/observação |
|---|---|---|
| Padrões de vela | Integrado na rota histórica; não chamado pelo engine | analyze_candles doji, hammer, shooting star, engulfing; direção=false, confirmação exigida |
| Padrões gráficos nomeados | Ausente no código atual | Busca não encontra double top/bottom, ombros-cabeça-ombros, triângulos/cunhas; não são mocks |
| Pivôs/linhas de tendência | Integrados | core/pullback_strategy.py _last_confirmed_pivots/_line_at e toque/exaustão/trigger; falso rompimento com pavio B15 |
| Suporte/resistência | Complementares, não duplicados | B15 max/min20 e apoio no resultado; pullback usa pivôs confirmados e linha dinâmica |
| Tendência/indicadores | Integrados no core | market_signals EMA12/26, RSI14, MACD9, ATR14; mesmas fórmulas causais de build_feature_frame; parity cache existente tests/test_phase4_parity.py |
| Volume | Integrado | market_signals média20, RiskAI zscore20 exclui atual da baseline; B15 mediana20; definições complementares e devem ser documentadas B17.2 |
| Volatilidade | Integrado | B15 ATR%; core ATR% limiar maxvol; PreMarketGate std20; regime razão range atual/média20; TrendAlignmentFilter bloqueia highvol/unknown |
| Regime | Integrado engine:503; multiplier não consumido | Detector tem high_volatility,strong_trend,low_volatility_sideways,normal; action_multiplier só log engine:504, grep sem outro consumidor. Não alterar sizing no B17.1 |
| Whale | Integrado no sniper, não main engine | manager:62 instancia; sniper:146 detecta, usa magnitude/sentimento/confiança para confluência e observações; detector testado test_strategy_refinements |
| Notícias/sentimento | Integrado engine e sniper | engine499 filtra fresh;506 sentiment;509 news_gate; sniper127 news_gate; command_manager offline bloqueia gate. Sem bypass regional |
| Features neurais | Integrado engine/backtest | engine56 FeaturePipeline;405 e420/455 usa10 colunas ohlcv_features_v2; backtest192; schema/hash registry existentes |
| Contexto B15 expandido | Separado intencionalmente | Anatomy/components/support/resistance/regime mult/news não acrescentados ao input neural10; risco de interpretar como features modelo, documentar contrato, não mudar pesos |
| Ingestão histórica/live | Reais históricos B16; feed core controlado por market_connector | B16 MySQL/read endpoints SHA; live Sandbox simulated; B14 integration fixture uses SimulatedExecutionBroker/ControlledRisk (test double explicit, não evidência prod) |
| Rastreabilidade | Existe e deve reutilizar | engine737 observations +803 decision snapshot: features/model votes/signal/regime/risk/gates/provenance contextuais; não criar novo schema agora |
| Votação/Gates | Preservados | aggregate_model_votes min weight1 engine474, disagreement/tie/missing invalid->HOLD; OrderManager TradingGateEvaluator; G1–G12 |
| Testes já existentes | Reutilizar | tests/test_analysis_readonly_safety.py missing secondary/offline; test_trend_alignment; test_model_pipeline causal schema; test_phase4_parity live/backtest; test_b14 integration virtual lifecycle; test_strategy_refinements whale/reversal |

Nenhuma modificação de engine, pesos, modelos, broker, ledger, Gates ou sinais realizada. Próximo: testes de contrato de conexão e matriz de auditoria (scripts/sandbox/b17_1_audit.py), relatório e evidência.

## Conclusão B17.1 — 14:34Z

Auditoria concluída no escopo autorizado; B17 global não concluída, B17.2 não iniciada. HEAD649a763/master, working tree B4–B17.1 sem commit/push/deploy. Nenhum arquivo de produção de trading, pesos, modelos, broker, ledger ou Gates alterado nesta unidade.

Entregues: tests/test_b17_1_integration_audit.py (7 testes), scripts/sandbox/b17_1_audit.py (matriz17 áreas), docs/ENGINEERING_B17_1_INTEGRATION_AUDIT.md, docs/evidence/b17_1/{audit_matrix.json,final_status.json,regression/*.log}. Matriz:16 áreas com implementação/conexão/limite de ativação e1 família ausente (padrões gráficos geométricos nomeados). Não declarar double top/triângulo/ombros/cunhas implementados. Padrões B15 são não direcionais; features neurais canônicas continuam10 ohlcv_features_v2; contexto expandido B15 separado. Whale é consumido no Sniper, desligado por default, não engine principal. Regime multiplier é log/metadado, não sizing. Confiança B15 é força do contexto; variável evidence calculada sem devolução e confidence_label aplicado no frontend B16.

Testes focados:120 passed,0failed,18,77s. Regressão local:873 coletados; seis exclusões explícitas (tests/test_b4_real_integrations.py5 opt-in externos + test_b16_frontend_history.py::test_real_postgresql_pagination_provenance_and_isolation1 isolado); **864 passed,0failed,3skipped,1deselected**,150,96s. PostgreSQL B16 isolado:1 passed,5,02s. KMS/Testnet sem credenciais são skips. Não usar agregado B16 para inferir inventário nominal; B17.1 tem contagem própria, verificada. Frontend não alterado, Chromium B16 aprovado preservado, não reexecutado.

Logs: docs/evidence/b17_1/regression/full_suite_final.log, focused_suite.log, postgresql_isolated.log. Evidência final_status.json contém audit_completed=true,b17_completed=false,b17_2_started=false,production_ready=false,orders_sent=0,models_promoted=0,execution_authorized=false,live=false,mainnet=false,no commit/deploy/credentials.

Próxima unidade: **B17.2 — decisão inteligente e rastreável**, não iniciada. Integrar/versionar contexto e features com equivalência demonstrada; validar15 cenários BUY/SELL/HOLD/BLOCKED, justificativas, outputs, risco, Gates e proveniência, preservando votação/pesos aprovados. Multiplicador e contratos de métricas são decisões explícitas, não mudanças implícitas. B17.3–B17.5 e validação operacional VPS permanecem pendentes; tudo estritamente simulado, sem ordens reais, Mainnet ou produção.

## B17.2 iniciada — 15:01Z, 2026-12-22

Pedido do usuário: `"iniciar FaseB17.2, com refinamento analisado, pesistido."`. Autorização iniciar B17.2; manter sem ordens reais/Mainnet/deploy/promoção pesos, preservar votação e G1–G12. Sandbox testes sintéticos/reais leves; treino/qualificação robusta VPS.

Plano aprovado internamente baseado `docs/ENGINEERING_B17_INTEGRATION_PHASE_PLAN.md` e `/home/ubuntu/upload/UpgradeB15-17.txt`: 15 cenários; decisões rastreáveis BUY/SELL/HOLD/BLOCKED; confiança não probabilidade; padrão não autorização; preservar v2 modelos.

Implementação em andamento:
- ai/refined_features.py: canônica10 v2 inalterada; sete complementares v3 body_ratio,upper_wick_ratio,lower_wick_ratio,volume_median_ratio20,true_range_ratio20,support_distance20,trend_persistence5. Causal prefix, UTC index, OHLCV validado, ratios constantes definidos1. RefinedFeatureSet.at(timestamp). require_refined_model_features adapter gated novo treino/scaler17; atual pesos v2 NÃO alterados.
- core/decision_trace.py: trace schema b17_2_decision_trace_v1; timestamp,symbol,timeframe,regime,patterns,indicators,model_outputs,strategy_evidence,risk,justification,gates,provenance; classes candidato vs execução; constantes authorization=false/orders0; bounded64KiB, hash; N/A gates separado de unknown blocked. Feed BLOCKED.
- database_manager: DecisionSnapshotConflictError; immutable duplicate ID contexts; UTC timestamps; get_decision_snapshot; list includes refined_decision. Sem migração/novo DB schema: before_context JSON existente.
- core/decision_snapshot: snapshot_id opcional.
- config.settings REFINED_DECISION_PERSISTENCE_ENABLED=true default.
- engine imports e feed/metadata/snapshot hook integrated; canonical10 model still v2; quality from snapshot.data_quality primary; trace after shadow risk before execution. DB exception propagates before exec → failclosed. Snapshot mode shadow separate observation even if SHADOW false when refined flag true. 44 pass/1 conflict fixed (timestamp default repeated id) before backtest integration; rerun5 pass targeted.
- core/backtest_engine: refined computed once full causal frame, .at(decision_index) next bar execution, persistent deterministic snapshot_id, model/pattern N/A if not configured, news/premarket/multi/alignment/microstructure/circuitbreaker N/A in deterministic backtest, risk estimated sizing, fees separate. Need test backtest trace.
- api/routers/engines.py: GET /decisions?symbol&limit1..200 and /decisions/{snapshot_id}, authenticated get_trader_user, read-only runtime DB, sanitized404/503, false/0 constants. Need tests.

Próximo: tests/test_b17_2_intelligent_decisions.py; 15 cenários controlled fixture reusing tests/test_b5_market_scenarios.frame and real calculate_market_signal/aggregate votes; persisted SQLite snapshots; feed B5 tests existing assert; API B14 make_harness; causal prefix; schema mismatch v2 stays; N/A semantics. Full regression same policy from B17.1 (ignore5 tests/test_b4_real_integrations.py, deselect isolated postgres real for separate run), new API E2E Chromium maybe not necessary unless UI touched; no UI currently. Generate plan, report ENGINEERING_B17_2_INTELLIGENT_DECISION_REPORT.md, evidence/b17_2/{decision_trace_matrix.json,final_status.json,regression logs}, update CURRENT_EXECUTION_STATE. B17 overall remains ongoing; B17.3 pending.

Sources/evidence user annex saved original `/home/ubuntu/upload/UpgradeB15-17.txt`; exact15: bullish,bearish,sideways,highvol,lowvol,sudden,volume expansion,false breakout,reversal,conflicting technical,negative news,positive news,missing/stale,model disagreement,connectivity.

## B17.2 — implementação e evidência concluídas em 2026-12-22

A unidade entregou `ai/refined_features.py`, `core/decision_trace.py`, integração em engine/backtest, persistência em `DecisionSnapshot.before_context_json`, API autenticada somente leitura e nove testes B17.2. A identidade do trace é determinística por evidência e snapshot; conflitos imutáveis são rejeitados, enquanto resultados futuros permanecem em after_context. Gates aprovados têm justificativa "aprovado"; Gates ausentes/truthy não-bool continuam bloqueantes.

Resultados: **9 passed** B17.2; **54 passed** focados; **873 passed, 0 failed, 3 skipped, 1 deselected** regressão completa em 164,45 s; **1 passed** PostgreSQL B16 isolado. Descoberta: 882 testes, cinco opt-in ignorados, uma exclusão PostgreSQL, três skips externos (dois KMS e um Testnet user-data-stream). Nenhum skip externo foi apresentado como aprovação.

As features v3 não substituem o contrato canônico de dez inputs v2. Pesos, modelos e Gates aprovados não foram alterados; nenhum artefato foi promovido. A confiança não é probabilidade. Os 15 cenários controlados produziram BUY/SELL/HOLD/BLOCKED com outputs, indicadores, padrões, risco, justificativas, Gates e proveniência, sempre com execution_authorized=false e orders_sent=0.

O replay estrutural registra 145 decisões e seis entradas virtuais em série sintética; não publica rentabilidade. O frontend não mudou, portanto E2E B16 foi preservado sem reexecução.

Próximo passo exato, somente sob nova solicitação: **B17.3 — validação de estratégias**. Replay cronológico com dados reais históricos, treino/validação/teste separados, execução em closed_at, stop/alvo/sizing/exposição/drawdown, taxas/spread/slippage/liquidez e sinais conflitantes. Pesos fixos e sem atualização automática. B17.4 (pipeline/lifecycle/falhas) e B17.5 (métricas por categoria) continuam pendentes. Produção BLOCKED, live=false, Mainnet proibida e nenhum commit/push/deploy nesta unidade.

## B17.4 iniciada — 15:40Z, 2026-12-22

Pedido explícito: `"iniciar faseB17.4, e finalizar faseB17. "`. Para encerrar B17 sem deixar requisitos declarados como executados sem prova, esta unidade incluirá B17.3 (validação histórica real) e B17.5 (métricas separadas) como unidades finais, além do pipeline B17.4. Não se declara conclusão financeira nem produção. B17.2 evidência: 873 passed/0 failed/3 skips/1deselected; 54 focados; 9 B17.2; PG1. Head649a763, master working tree sem commit.

Inventário inicial reutilizável: datasets reais certificados gzip BTCUSDT/ETHUSDT 34.319 barras cada no manifest, schema timestamp/OHLCV compatível com `load_ohlcv_csv`; BacktestEngine cronológico já usa decisão barra-1 e preço next-open, registra trace; SimulatedExecutionBroker com fills explícitos/parciais/taxas, reconhecedor/reconciliação B4/B11/B13, PositionManager e DB ledger existentes; B14 lifecycle e Gates G1–G12 reais já validados. Real RiskAI periódico exige EquityLedger balance_snapshot + sem posição aberta e Kelly exige retornos verificados (hoje `get_verified_trade_returns` None), portanto os testes de execução continuam usando adapter controlado explícito; testes separados validam RiskAI real fail-closed e limites de sizing/exposição. Nenhum bypass ou credencial.

Plano de entregas: core/performance_evidence.py (métricas definidas e categorias separadas); core/strategy_validation.py (splits causais treino/validação/teste com purge/embargo, manifests SHA, sem atualizar pesos); tests/test_b17_4_integrated_pipeline.py (real feed/sinal/B15→B16 output→estratégia→Gates/risco→OrderManager→broker virtual→ledger→trace, idempotência/duplicate/reject/partial fees/PnL/reconcile/recovery/failclosed), tests/test_b17_5_performance_evidence.py (métricas e separação sem misturar dados). Executar replay real dos splits e gerar evidência b17_final. Atualizar report ENGINEERING_B17_INTEGRATION_VALIDATION_REPORT.md e estado; regressão completa com PostgreSQL/Redis locais; não push/deploy/Mainnet/ordens reais.

### Notas de execução B17.3–B17.5

`core/strategy_validation.py` criado: load_certified_market_file(manifest_path,symbol,root), chronological_splits ratios60/20/20 gap3 label3, real_market_replay_audit. Datasets locais manifest `data/manifests/binance_spot_1h_2022-01_2025-11.json`, consolidated BTCUSDT `data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz` sha ea0a3382086f8fba9d734a24073ebef0f7199cce1a4393691fbfdfeea6a10766 34319 rows gaps1; ETH `data/raw/binance/spot/ETHUSDT-1h-2022-01_2025-11.csv.gz`; schema timestamp/open/high/low/close/volume UTC. Fonte real autorizada fornecida projeto sem chamada externa nova.

Reuse tests/test_b14_integration.make_harness (controlled Risk test double documented), real TradingGateEvaluator G1–G12; SimulatedExecutionBroker idempotent/partial fill tests B13; PositionManager/DB ledger. Real RiskAI `_period_loss_status` requires EquityLedger balance_snapshot complete no open positions; `get_verified_trade_returns` intentionally None → Kelly cannot activate yet. Tests must distinguish real RiskAI failclosed and controlled risk successful E2E. Harness restore existing `ExecutionEngine(settings,broker,cache,db)`.

B17.3 script run each split with BacktestEngine(None or DB) settings PULLBACK_STRATEGY_ENABLED=False, FRICTION_ENABLED=True, spread .01 tick .01 seed42, minconf .55, ensemble off, fixed weights. B17.5 new performance_evidence.py metrics definitions, category labels. Report ENGINEERING_B17_INTEGRATION_VALIDATION_REPORT.md. Do not claim B17 complete if external requirements not verified; sandbox engineering B17 can finish with production blockers explicit.

## B17.4/fechamento B17 concluídos — 16:03Z, 2026-12-22

B17.1/2/3/4/5 engenharia Sandbox validada; produção BLOCKED. Entrega: core/strategy_validation.py (SHA canônico, splits60/20/20 purge3, replay audit), core/integration_pipeline.py (B15/B16 failclosed), core/performance_evidence.py (categorias e métricas), scripts/sandbox/b17_final_evidence.py; testes9 B17.3/11 B17.4/9 B17.5, B17.2 preservada9;58 focados. Full final903 passed/0 failed/3skips/1deselected170,99s, PostgreSQL isolado1passed5,08s. Descoberta907,5opt-in ignorados,PG1deselected. Evidência docs/evidence/b17_final/{strategy_validation,performance_evidence,real_market_backtests,final_status,validation_results}.json,regression. Relatório ENGINEERING_B17_INTEGRATION_VALIDATION_REPORT.md, tracker/state/B17.2 sumário atualizados. Dados reais BTC/ETH34319,6splits68416decisões4721trades;retornos simulados negativos,PF0,85415845, falso sinal inclui empates<=0. B15/B16 modelo completo histórico NÃO executado; backtest técnico estrutural, E2E controlled voto testdouble e ControlledRisk explícitos, RiskAI real failclosed. Nenhum ajuste de pesos/promoção/ordens reais/Testnet/commit/push/deploy. Base649a763.

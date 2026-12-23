# B17.1 — Auditoria das conexões B15 → inteligência → core

Data: 2026-12-22. Fase: **B17.1 concluída no escopo de auditoria**. Base: B16 consolidada, HEAD `649a763`, branch `master`, working tree B4–B17.1, sem commit/push/deploy. Esta entrega **não declara a B17 concluída**, não inicia B17.2 e não altera decisões, pesos, modelos, broker, ledger ou Gates G1–G12.

## 1. Resultado executivo

A inteligência técnica B15 **está conectada ao core por rotas e contratos distintos**, mas o loop de negociação e a análise histórica de velas não são o mesmo caminho. O engine usa indicadores causais, sinal técnico, notícias, regime, alinhamento de tendência, risco, votos e Gates já existentes. A análise B15 é consumida pelo catálogo histórico/API/frontend B16; não é chamada pelo engine de trading.

A auditoria reconhece **17 áreas funcionais**: 16 têm implementação existente com conexão, contrato separado ou limite de ativação explicitamente mapeado; **1 família de padrões gráficos geométricos nomeados está ausente**. Não foram encontrados simuladores que fingem reconhecer double top, triângulos, ombros-cabeça-ombros ou cunhas. Não confundir essa lacuna com padrões de vela, pivôs, linhas de tendência ou suporte/resistência, que existem.

Três achados merecem atenção na B17.2, sem correção nesta unidade:

1. **`MarketRegimeDetector.action_multiplier` é metadado/log, não um multiplicador de posição consumido.** A classificação e os índices participam do alinhamento; o multiplicador `1.2/0.8/1.0` não altera sizing, pesos ou sinais no código auditado.
2. **O detector de whale não é globalmente desconectado.** Está instanciado no manager e consumido pelo Sniper; não é chamado pelo loop principal. O Sniper permanece desligado por padrão e não foi ativado nesta sessão.
3. **As 10 features neurais canônicas são `ohlcv_features_v2`.** Anatomia B15, padrões, S/R20, notícias e multiplicador de regime são contexto separado, **não features de entrada já adicionadas aos modelos**. Essa distinção evita declarar integração neural inexistente.

## 2. Entrada, escopo e limites

Foram relidos o plano B17, a continuidade B16, a regressão e os módulos reais do engine, inteligência, feed, risco, votação e execução. A saída esperada da B17.1 é inventário e testes de conexão, não autorização de negociação. O Sandbox é local; nenhuma credencial foi gerada, nenhum novo provedor foi acessado e nenhuma ordem real ou Mainnet foi acionada.

O baseline B16 usado é **858 passed, 0 failed, 8 skipped, 2 deselected**, com PostgreSQL local e Chromium aprovado. A B17.1 acrescenta somente testes/script/evidências/relatório, não modifica a lógica de trading. O E2E Chromium não foi reexecutado porque não há alteração de frontend nesta unidade; sua evidência aprovada continua em `docs/evidence/b16/browser_acceptance.json`.

## 3. Inventário verificado

A matriz completa com evidências e limitações está em `docs/evidence/b17_1/audit_matrix.json`, gerada por `scripts/sandbox/b17_1_audit.py`. Status distinguem explicitamente integração, rota somente leitura, metadado, desligamento e ausência.

| Área | Estado | Conexão real e limite |
|---|---|---|
| Padrões de vela | Implementado, histórico somente leitura | Doji, martelo/estrela cadente com contexto, engulfing e rompimento com pavio. `directional=false`, confirmação exigida. Não chamado pelo engine. |
| Padrões gráficos nomeados | Ausente | Nenhum detector geométrico de double top/bottom, ombros-cabeça-ombros, triângulos/cunhas. |
| Suporte/resistência | Implementado, contratos complementares | B15 max/min20; pullback usa pivôs confirmados e linha dinâmica no engine. Não são a mesma definição. |
| Tendência | Integrado | Componente EMA no sinal; `TrendAlignmentFilter` veta incerteza e contra-tendência sem confirmação. Passar não autoriza. |
| Volume | Integrado | Sinal usa média20; RiskAI usa z-score20; B15 mediana20. São métricas distintas. |
| Volatilidade | Integrado | ATR%, desvio dos retornos no pre-market e razão high-low no regime; não são intercambiáveis. |
| Indicadores técnicos | Integrado, equivalência já testada | EMA12/26, RSI14, MACD9, ATR14. Pipeline canônico e cache causal já têm testes de paridade. |
| Regime | Integrado, multiplicador somente metadado | Classificação/índices usados no alinhamento e snapshots; multiplicador apenas logado no engine. |
| Notícias/sentimento | Integrado | Sentimento e direção no sinal; artigos vencidos/futuros filtrados; gate fecha entradas quando indisponível. |
| Whale/liquidez | Integrado no Sniper, desligado por padrão | Manager instancia; Sniper detecta e aplica confluência/risco/Gates. Não é voto do engine principal. |
| Feature engineering | Integrado, contrato de contexto separado | 10 features causais `ohlcv_features_v2` alimentam Transformer/LSTM/Ensemble. Contexto expandido B15 não está nessa entrada. |
| Histórico real | Integrado, DB somente leitura | B16 840 velas com SHA-256; catálogo, página e análise. Trading feed continua separado. |
| Ingestão de mercado | Implementado, execução simulada por padrão | Feed com frescor/OHLCV e erros; doubles de teste explícitos. Sem validação operacional de mercado contínuo. |
| Pullback | Integrado com Gates | EMA200, pivôs, toque, exaustão RSI/volume, trigger, stop/alvo; direção do modelo precisa coincidir. |
| Fluxo/custos | Integrado | Book, dominância, confirmação obrigatória, spread/slippage; falta de book não vira dado saudável. |
| Risco/votação/Gates | Integrado e preservado | Votação fail-closed, risco, boundary OrderManager e G1–G12; nenhum ajuste autorizado nesta auditoria. |
| Rastreabilidade | Integrado parcialmente | Shadow guarda features, votos, regime, risco e proveniência; falta contrato unificado dos 15 cenários BUY/SELL/HOLD/BLOCKED para B17.2. |

### 3.1 Conexões que não devem ser duplicadas

O engine já reutiliza `FeaturePipeline`, `MarketRegimeDetector`, `PatternMemory`, NewsProcessor, `calculate_market_signal`, pullback, PreMarketGate, TrendAlignmentFilter, RiskAI, VotingSystem, custos/microestrutura e snapshots. Não se criou um segundo regime detector, um segundo news processor ou um novo VotingSystem.

`PatternMemory` usa assinatura de mercado; a anatomia B15 não é inserida nessa assinatura. É uma separação verificada, não uma integração implícita. O histórico B15 tem contrato `b15_candle_analysis_v1`, com `execution_authorized=false`, `production_eligible=false` e `orders_sent=0`. A confiança B15 é força heurística do contexto, não probabilidade calibrada; a variável local `evidence` é calculada, mas não devolvida, e o dicionário não inclui `confidence_label` — o rótulo foi aplicado no frontend B16. A ausência de sinais direcionais em dados antigos ou com lacunas é HOLD/segurança, não falha de renderização.

## 4. Testes adicionados e regressão

Foi adicionado `tests/test_b17_1_integration_audit.py`, com sete testes focados:

- igualdade entre o feature builder canônico e o pipeline incremental, schema estável e correspondência dos indicadores B15;
- ausência de importação de executor/Gates pelo módulo B15 e confirmação de padrões não direcionais;
- efeito numérico controlado de sentimento no sinal core, sem criar ordem e sem transformar HOLD em compra;
- conexão do whale detector ao Sniper/manager, não ao engine;
- regime com multiplicador finito apenas em metadados, não no alinhamento;
- fail-closed da votação para modelos ausentes e desacordo;
- consistência da matriz estática, produção bloqueada e zero autorização de ordens.

Fixtures sintéticos têm índice UTC e apenas velas fechadas. A primeira tentativa expôs uma separação válida: o fixture originalmente sobrecomprado/contraditório retornava HOLD sem indicadores comparáveis. O fixture passou a ser oscilante, com volume variável, para testar igualdade numérica sem forçar o algoritmo a emitir direção. A neutralidade B15 e os casos inválidos continuam cobertos pelos testes B15 existentes.

**Bateria focada:** 120 passed, 0 failed. Incluiu B17.1, B15, segurança de análise, alinhamento, paridade Phase4, pipeline/modelos, whale/reversão, cenários B5, auditoria de decisão, Gates B8 e lifecycle B14.

A regressão completa usa PostgreSQL local, Redis local e política explícita de exclusão dos cinco testes opt-in externos em `tests/test_b4_real_integrations.py` e do teste PostgreSQL B16 isolado, que foi executado separadamente. Os testes KMS/Testnet sem credenciais são skips identificáveis, não aprovação externa. A descoberta efetiva foi de **873 testes**; com seis exclusões explícitas, a regressão executou 868 testes: **864 passed, 3 skipped, 1 deselected**, em **150,96 s**. A diferença líquida em relação ao agregado publicado da B16 é de cinco testes, apesar dos sete novos B17.1; a B16 não preservou o inventário nominal e seu agregado não é usado para provar que cada teste antigo continua coletado. A contagem e o resultado abaixo são os verificados nesta execução, sem apresentar um teste não executado como aprovado.

| Execução | Resultado | Log |
|---|---|---|
| Focada B17.1 + módulos de integração | 120 passed, 0 failed | `docs/evidence/b17_1/regression/focused_suite.log` |
| Regressão completa local | **864 passed, 0 failed, 3 skipped, 1 deselected; 150,96 s** | `docs/evidence/b17_1/regression/full_suite_final.log` |
| PostgreSQL B16 isolado | **1 passed; 5,02 s** | `docs/evidence/b17_1/regression/postgresql_isolated.log` |
| Chromium | Não reexecutado, sem mudança frontend | Evidência aprovada B16 preservada |

## 5. Arquivos e módulos

Arquivos novos da B17.1: `tests/test_b17_1_integration_audit.py`, `scripts/sandbox/b17_1_audit.py`, este relatório, continuidade e evidências em `docs/evidence/b17_1/`. Não há alteração de arquivo de produção de trading nesta unidade.

Módulos reutilizados, sem duplicação: `core/engine.py`, `core/candle_analysis.py`, `ai/feature_pipeline.py`, `core/feature_pipeline.py`, `core/market_signals.py`, `core/regime_detector.py`, `core/pattern_memory.py`, `core/pullback_strategy.py`, `core/pullback_registry.py`, `core/news_gate.py`, `data/news_processor.py`, `core/trend_alignment.py`, `core/pre_market_gate.py`, `core/flow_analysis.py`, `core/microstructure.py`, `risk/risk_ai.py`, `core/model_voting.py`, `execution/order_manager.py`, `execution/trading_gates.py`, `core/decision_snapshot.py`, `ai/whale_detector.py`, `core/sniper_engine.py` e `core/manager.py`. O uso real do Sniper está identificado, mas não ativado.

## 6. Segurança, dependências e bloqueadores

- Sem credenciais novas, rotação automática, segredos em relatórios, logs de credenciais ou cofre alterado.
- Sem ordens reais, Mainnet, deploy, push/commit ou habilitação de live/autonomia.
- Produção **BLOCKED**: 0 modelos reais `production_eligible`; sem VPS/soak, throughput, latência operacional ou backup-restore validados.
- Testnet externa continua com instabilidade HTTP451 registrada na B15; nenhum proxy/bypass foi usado. KMS/Testnet não são aprovados pelos skips.
- Sem reescrita de fórmulas para “harmonizar” métricas que ainda não tiveram equivalência semântica demonstrada. Média20, mediana20, z-score20, ATR%, desvio e razão de faixa devem ter nomes/contratos explícitos antes de qualquer composição futura.

A evidência B16 `final_status.json` registra `deselected=2` e, no relatório, cinco opt-in externos. Para não mascarar essa diferença, a execução B17.1 enumera explicitamente os cinco testes externos e o teste isolado, informa as exclusões efetivas no log e mantém skips externos como skips. Não se reivindica que um teste não executado passou.

## 7. Próxima unidade — B17.2, não iniciada

A recomendação é **B17.2 — decisão inteligente e rastreável**, com contrato versionado dos contextos técnicos e uma integração avaliada de features ao pipeline existente. A integração não pode alterar pesos aprovados, votação, risco ou Gates sem demonstração e autorização. O contrato deve distinguir:

- features de entrada do modelo versus contexto explicativo;
- nomes e janelas das métricas de volume/volatilidade/S-R;
- regime e multiplicador, com decisão explícita sobre consumir ou não consumir;
- notícia fresh/offline/stale e seu efeito fail-closed;
- decisão final BUY/SELL/HOLD/BLOCKED com outputs, justificativa, risco, Gates e proveniência.

Os 15 cenários e a comparação de decisões pertencem à B17.2. Replay cronológico, separação treino/validação/teste, pipeline virtual e evidência de performance continuam B17.3–B17.5. Nenhum resultado de auditoria ou backtest deve ser apresentado como lucro futuro.

## 8. Entrega

A B17.1 consolidou a fronteira entre inteligência histórica B15, contexto técnico do core, modelos, Sniper e execução, com evidência executável. A B17 permanece **em andamento**; a próxima unidade autorizada será B17.2, apenas quando solicitada. Tudo continua estritamente simulado no Sandbox, sem produção ou ordens reais.

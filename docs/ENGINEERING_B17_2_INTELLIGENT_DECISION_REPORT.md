# B17.2 — Decisão inteligente e rastreável

**Status:** implementação e validação de evidência concluídas no Sandbox em 22/12/2026. Unidades finais B17.3–B17.5 e pipeline B17.4 concluídas na unidade de fechamento; B17.2 permanece evidência histórica desta unidade.

A B17.2 adiciona sete features complementares de contexto e persiste uma decisão rastreável para BUY, SELL, HOLD e BLOCKED. A persistência reutiliza `DecisionSnapshot`, sem nova tabela ou migração. Os dez inputs canônicos, os pesos e os Gates aprovados permanecem inalterados. Nenhuma ordem real foi enviada; `execution_authorized=false` e `orders_sent=0` estão gravados em cada trace.

## 1. O que estava finalizado antes desta unidade

A B17.1 concluiu a auditoria de conexão B15 → inteligência → core. Dezesseis das 17 áreas auditadas têm implementação conectada ou reutilizada. Padrões gráficos geométricos avançados permanecem ausentes. A auditoria verificou que o multiplicador de regime é metadado, que o detector de whales pertence ao Sniper e que padrões de vela e notícias não concedem autorização de execução. Sua regressão aprovou 864 testes locais.

A B17.1 não reabriu o frontend. A aceitação Chromium aprovada na B16 continua preservada, sem nova execução E2E nesta unidade, pois nenhuma tela foi alterada.

## 2. Features refinadas e contrato canônico

`ai/refined_features.py` define `ohlcv_refined_v3`, com os dez inputs de `ohlcv_features_v2` mais sete colunas de contexto. O teste compara a parcela canônica quadro a quadro com `build_feature_frame`: não há substituição de fórmula ou mudança de ordem dos inputs v2.

| Feature complementar | Leitura causal |
|---|---|
| `body_ratio` | Corpo absoluto dividido pela faixa da vela atual |
| `upper_wick_ratio` | Pavio superior dividido pela faixa atual |
| `lower_wick_ratio` | Pavio inferior dividido pela faixa atual |
| `volume_median_ratio20` | Volume atual dividido pela mediana das últimas 20 barras |
| `true_range_ratio20` | True range atual dividido pela mediana das últimas 20 barras |
| `support_distance20` | Preço de fechamento sobre o menor low das últimas 20 barras, menos 1 |
| `trend_persistence5` | Média do sinal dos retornos das últimas cinco barras |

O cálculo exige índice UTC explícito, timestamps únicos e crescentes, OHLCV finito e high/low compatíveis. Um quadro com barra futura adicional não altera nenhuma feature anterior. O warmup é explícito: `model_ready=false` e `latest=null` quando a última linha não é finita. Razões com baseline mediano constante positivo retornam 1, sem sinal direcional inventado. `volume_zscore` com variância zero continua indefinido no contrato v2; a refinada não fabrica esse valor.

`require_refined_model_features` é um adaptador explícito para um futuro treinamento de 17 inputs. Um scaler de dez inputs não pode ser reutilizado como se fosse v3. Nenhum artefato foi treinado, calibrado ou promovido nesta unidade. A ativação de um modelo v3 exige novo artefato compatível e validação out-of-sample no VPS.

## 3. Decisão e proveniência persistidas

`core/decision_trace.py` produz `b17_2_decision_trace_v1`, limitado a 64 KiB e protegido por `record_hash`. A identidade `trace_id` é determinística por evidência e `snapshot_id`; repetir a mesma evidência não cria uma nova identidade. Evidência alterada produz outra identidade.

Cada registro contém timestamp, símbolo, timeframe, regime, padrões detectados, indicadores, outputs dos modelos, evidência da estratégia, avaliação de risco, justificativas, resultados de Gates e proveniência do dataset. BUY e SELL identificam candidatos direcionais. HOLD identifica ausência de candidato. BLOCKED identifica candidato sem Gates suficientes ou falha de dados/feed.

Os 14 nomes de Gates são sempre explícitos. Um Gate indisponível bloqueia um candidato direcional; um Gate declarado `not_applicable` é separado dos aprovados e dos desconhecidos. A camada sintética de validação marca como não aplicável o que não faz parte do cenário controlado. O engine live preenche os Gates reais do pipeline. O backtest não simula notícias, pré-mercado ou microestrutura inexistentes.

A confiança tem a semântica `uncalibrated_evidence_strength_not_probability`. BUY/SELL no trace são evidência de candidato, não permissão de execução. O `OrderManager` continua como única autoridade de ordens. Padrões de vela nunca autorizam execução.

## 4. Persistência e integração

`database_manager.py` mantém o schema existente e grava o trace em `before_context_json["refined_decision"]`. Consultas listam e recuperam o trace junto ao snapshot. Um `snapshot_id` repetido com conteúdo imutável igual é idempotente. Conteúdo diferente gera `DecisionSnapshotConflictError` e não sobrescreve a evidência original. O contexto posterior permanece separado em `after_context`.

`core/engine.py` integra as features e o trace ao loop de shadow. `core/backtest_engine.py` calcula o quadro causal uma vez e seleciona a linha da vela de decisão anterior. O preço de execução pertence à barra seguinte; `execution_at` é posterior ao fechamento usado na evidência. Uma falha de persistência ocorre antes da execução e impede que o ciclo prossiga.

A configuração `REFINED_DECISION_PERSISTENCE_ENABLED` tem default `true`. Seu desligamento remove a persistência refinada; não habilita negociação nem autoriza ordens. O feed indisponível continua gerando observação HOLD explícita e trace BLOCKED, sem preço ou confiança fabricados.

## 5. API somente leitura

`GET /decisions` aceita `symbol` e `limit` entre 1 e 200. `GET /decisions/{snapshot_id}` recupera um registro. Ambas exigem usuário autenticado de trading, usam a base do runtime e não atualizam registros. Respostas inexistentes retornam 404; parâmetros inválidos retornam 422. As respostas reafirmam `execution_authorized=false` e `orders_sent=0`. O teste confirma que o broker virtual permanece sem ordens após as consultas.

## 6. Os 15 cenários controlados

A matriz sintética usa `calculate_market_signal` e votação reais sobre fixtures controlados. Ela valida a camada de evidência e classificação; não é homologação live, performance de estratégia ou prova de lucro.

| Cenário | Decisão registrada | Evidência |
|---|---|---|
| Tendência de alta | BLOCKED | Candidato buy; confiança e Gates insuficientes |
| Tendência de baixa | SELL | Candidato direcional consistente |
| Lateralização | HOLD | Sem direção suficiente |
| Volatilidade alta | BLOCKED | Candidato sell rejeitado; justificativa de volatilidade preservada |
| Volatilidade baixa | HOLD | Sem candidato direcional |
| Movimento súbito | BUY | Candidato direcional com evidência favorável |
| Expansão de volume | BLOCKED | Razão de volume acima de 1; candidato sem Gates suficientes |
| Falso rompimento | HOLD | Sem candidato direcional confirmado |
| Reversão de tendência | SELL | Direção compatível com a reversão sintética |
| Sinais técnicos conflitantes | BLOCKED | Candidato sem evidência/Gates suficientes |
| Notícia negativa | SELL | Sentimento preservado na evidência |
| Notícia positiva | HOLD | Score melhora; ainda sem candidato executável |
| Dados ausentes/obsoletos | BLOCKED | Sem candle ou preço fabricado |
| Desacordo entre modelos | HOLD | Votação retorna `model_disagreement`; entrada bloqueada |
| Falha de conectividade | BLOCKED | Erro de feed preservado no trace |

A matriz completa está em `docs/evidence/b17_2/decision_trace_matrix.json`. Os 16 snapshots desse teste são persistidos em SQLite e recuperados sem autorização de execução.

## 7. Testes e evidências

| Execução | Resultado verificado |
|---|---|
| B17.2 isolado | 9 passed, 0 failed |
| Focada B17.2 + B17.1 + decisão/auditoria + snapshot + pipeline + B14 | 54 passed, 0 failed |
| Contrato de rotas API | 9 passed, incluindo as duas novas rotas |
| Replay estrutural de backtest | 145 decisões, 6 execuções virtuais, repetição com os mesmos snapshot IDs; sem métricas de lucro declaradas |
| PostgreSQL B16 isolado | 1 passed |
| Regressão completa local | **873 passed, 0 failed, 3 skipped, 1 deselected; 164,45 s** |

O backtest estrutural usa uma série sintética com `PULLBACK_STRATEGY_ENABLED=false`, apenas para obter candidatos e entradas no replay controlado. Não se declara rentabilidade. A evidência `backtest_trace_audit.json` separa explicitamente essa categoria de qualquer resultado histórico ou live.

A regressão completa usa a mesma política B17.1: os cinco testes opt-in de `tests/test_b4_real_integrations.py` são excluídos; o teste PostgreSQL B16 é executado isoladamente; PostgreSQL e Redis locais estão disponíveis. Nenhum teste externo não executado é apresentado como aprovado.

A descoberta confirmou 882 testes: cinco do arquivo opt-in externo ignorado e 877 no restante. A exclusão explícita do PostgreSQL isolado deixou 876 selecionados. Desses, 873 executaram com sucesso e três permaneceram skips identificáveis, sem misturar os cinco ignorados e o teste excluído. Os skips são dois opt-in KMS sem credencial configurada e um Testnet user-data-stream sem credencial. O resultado está registrado em `docs/evidence/b17_2/final_status.json` e no log completo `full_suite_final.log`.

## 8. Limitações e restrições operacionais

Não há modelo real `production_eligible`. A B17.3 ainda deve separar treino, validação e teste out-of-sample em replay cronológico de mercado real. Custos, spread, slippage, liquidez e cenários de estratégia ainda precisam de evidência histórica específica. Padrões gráficos geométricos nomeados continuam ausentes. Soak, latência operacional, backup e validação contínua permanecem no VPS.

Testnet e KMS sem credenciais configuradas são skips identificáveis, não aprovação externa. O Testnet externo instável por região permanece registrado na evidência B15. Nenhuma chamada Mainnet, rotação de credencial ou geração automática de segredo foi realizada.

**Produção:** BLOCKED. **Live:** false. **Sniper:** desligado. **Ordens reais:** proibidas. O working tree não foi enviado ao GitHub nesta unidade; o último commit verificado continua `649a763`.

## 9. Próxima unidade

A próxima unidade é **B17.3 — validação de estratégias**, que não foi iniciada. Ela deve usar replay cronológico de dados reais, separar períodos de treino/validação/teste e manter os pesos fixos durante a avaliação. A B17.4 deve fechar o pipeline integrado de execução simulada, lifecycle, reconciliação, falhas e recuperação. A B17.5 deve produzir métricas separadas por categoria de dados e execução.

## Arquivos e evidências

A implementação está em `ai/refined_features.py`, `core/decision_trace.py`, `core/engine.py`, `core/backtest_engine.py`, `database_manager.py`, `core/decision_snapshot.py`, `config/settings.py` e `api/routers/engines.py`.

Os testes estão em `tests/test_b17_2_intelligent_decisions.py`. O contrato API foi atualizado em `tests/test_application_factory.py`. As evidências estão em `docs/evidence/b17_2/` e a continuidade em `docs/ENGINEERING_B17_CONTINUITY.md`.

## Fechamento B17 — atualização de 22/12/2026

A B17.2 continua aprovada pelo mesmo conjunto de nove testes. A unidade de fechamento entregou B17.3, B17.4 e B17.5, com validação histórica certificada e métricas desfavoráveis dos backtests técnicos estruturais. Não houve mudança de pesos, features canônicas v2, votação ou Gates nesta continuidade. Relatório final: `ENGINEERING_B17_INTEGRATION_VALIDATION_REPORT.md`; evidência: `docs/evidence/b17_final/`. Produção permanece BLOCKED.

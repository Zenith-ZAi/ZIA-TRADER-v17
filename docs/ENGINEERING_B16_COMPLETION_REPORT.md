# B16 — relatório de conclusão do histórico persistido no frontend

Data: 2026-12-22. Ambiente: Sandbox de engenharia. Base preservada: B15, commit local `649a763`. A B16 alimenta o painel com candles reais já certificados. Não promove modelos, não ativa autonomia, não executa ordens e não habilita Mainnet.

## O que foi consolidado

O banco de desenvolvimento contém 840 candles de dois datasets. A ingestão local grava 120 velas da Binance public REST e 720 velas da Yahoo Finance chart API. Os dois manifests são verificados por SHA-256 antes de qualquer escrita. A ingestão repetida é idempotente e não substitui proveniência já registrada.

| Dataset | Velas fechadas | Último fechamento | Lacunas no intervalo observado | Hash SHA-256 (início) |
|---|---:|---|---:|---|
| Binance BTCUSDT | 120 | 2025-12-01 00:00 UTC | 0 | `2989cbeee6bd` |
| Yahoo BTC-USD | 720 | 2026-12-17 03:30 UTC | 1 | `22b5b69c45fe` |

Yahoo permanece referência em USD, não cotação BTCUSDT. O volume nativo é identificado, sem normalização inventada. A cobertura é calculada apenas dentro dos limites observados; ela não certifica continuidade ponta a ponta. As 120 velas B14 são históricas e antigas, por isso a análise retorna `HOLD` e `stale_data`. O Yahoo retorna `HOLD` e `insufficient_coverage` por causa da lacuna. Nenhum dos dois casos gera contexto direcional ou ordem.

A tabela `market_candle_datasets_v1` guarda provedor, símbolo do provedor, hash do dataset, unidade de preço, status da cotação, volume, caminho do manifesto e horário de ingestão. A revisão Alembic `b16f4a9c8e21` adiciona apenas essa tabela. Ela recusa adotar uma tabela preexistente. O downgrade apaga a tabela apenas se ela estiver vazia; com proveniência, os dados e a tabela são preservados. Guardas de cofre, ledger e candles de B4/B5 continuam sendo avaliadas nas suas próprias revisões.

![Fluxo real de histórico somente leitura B16](diagrams/b16_history_readonly_flow.png)

## Contratos de leitura

`GET /market/candles/catalog` apresenta os datasets persistidos, agregados limitados e proveniência pública. `GET /market/candles` devolve página cronológica, do mais recente para o mais antigo, com cursor exclusivo, cobertura exata da página, contagem de lacunas estritas e somente candles já fechados. A exclusão de vela aberta usa o horário de fechamento, não apenas a abertura.

`GET /market/candles/analysis` reutiliza a lógica B15 sobre dados persistidos. Símbolo, timeframe, fonte, limites, cursor e frescor são validados. Erros de banco retornam uma mensagem sanitizada. As respostas declaram `execution_authorized=false`, `production_eligible=false` e `orders_sent=0`. A fonte legada `alpha_vantage` continua apenas como alias de leitura, sem registro de proveniência novo.

O script de ingestão recusa produção, destinos remotos e SQLite fora do caminho local aprovado. Nenhum segredo de Binance, AWS ou Testnet é necessário para esta ingestão.

## Correções encontradas pela validação real

O teste autenticado no Chromium não se limitou à presença do HTML. Ele encontrou quatro falhas de integração e lógica.

1. A primeira opção do catálogo usava `available[0].key`, mas essa propriedade existia apenas no objeto copiado para o `Map`. A seleção ficava vazia e nenhuma página era solicitada. A chave canônica passou para `ZIAState.datasetKey` e é usada também na seleção fallback.
2. A guarda B16 bloqueava qualquer downgrade abaixo da revisão, inclusive com somente dados de cofre, ledger ou candles antigos e nenhuma proveniência B16. Isso impedia os testes legados de alcançar suas próprias guardas. O downgrade agora consulta somente a evidência desta revisão e preserva a mensagem `Downgrade blocked` quando há risco auditável.
3. O botão de análise contava as 120 velas do banco, mesmo com só 20 no gráfico. Isso permitiria analisar uma janela que não estava visível. `ZIAState.analysisEnabled` exige de 35 a 500 velas visíveis. A requisição usa exatamente `historyVisibleRows`, não o total armazenado.
4. Trocar fonte ou tamanho de página mantinha o gráfico anterior sob o novo seletor. `clearHistoryData` limpa imediatamente o SVG, KPIs, tabela, cursor, proveniência e análise. A carga da nova janela fica explícita no botão “Carregar velas”. O catálogo e a seleção permanecem disponíveis.

O CSS também passou a impedir que a regra de layout do login sobreponha `[hidden]` do painel. A verificação visual confirmou que a tela de login não permanece sobre o painel autenticado.

## Validação executada

| Bateria | Resultado |
|---|---|
| B16 + migrações B4/B5 + frontend/API + integração | 56 passed, 1 skipped externo, 1 deselected isolado |
| Contratos B16/frontend/API/integração, sem externos | 54 passed, 1 deselected isolado |
| Chromium autenticado, backend local somente leitura | Aprovado: 100 velas; página antiga 20; tabela 10; zero erros JS; zero respostas HTTP com falha |
| PostgreSQL isolado para B16 | 1 passed em 5,30 s; símbolo único e remoção explícita de candles e proveniência |
| Regressão local completa com PostgreSQL | **858 passed, 0 failed, 8 skipped, 2 deselected** em 151,00 s |

O teste E2E cobre seleção da Binance, SHA-256 visível, gráfico de velas, paginação sem acumular páginas, análise bloqueada por frescor, troca para Yahoo com limpeza imediata, carga explícita, paginação Yahoo e análise bloqueada por lacunas. Não houve erro JavaScript nem resposta HTTP com falha. O limite de velas usado é de 500 no backend, restrito a 35–500 para análise.

![Gráfico real com 100 candles Binance](evidence/b16/binance_chart_100.png)

## Evidências e rastreabilidade

- [Log completo da regressão final](../evidence/b16/full_suite_final.log)
- [Validação PostgreSQL isolada](../evidence/b16/postgresql_isolated.log)
- [Log de aceitação do Chromium](../evidence/b16/browser_acceptance.log)
- [Ingestão e catálogo](../evidence/b16/ingestion.json)
- [Aceitação no navegador](../evidence/b16/browser_acceptance.json)
- [Painel autenticado Yahoo, gráfico e análise](../evidence/b16/history_authenticated_yahoo.png)
- [Teste reproduzível E2E local](../scripts/sandbox/b16_browser_e2e.py)
- [Inserção histórica local segura](../scripts/sandbox/b16_populate_history.py)
- [Registro de continuidade B16](ENGINEERING_B16_CONTINUITY.md)

Os scripts E2E recusam destinos fora de loopback e produção. Credenciais demo são apenas locais e não são gravadas em evidências. O token do navegador permanece em memória, sem localStorage/sessionStorage.

## Integração direta com a B15

A rota B16 de análise chama `core.candle_analysis.analyze_candles` sem reimplementar a inteligência. O contrato de features B15 fornece RSI, ATR percentual, EMAs, MACD normalizado e volume relativo. Suporte e resistência são incluídos pelo resultado B15. A B16 acrescenta cobertura exata, proveniência do dataset e bloqueio de lacunas antes de apresentar contexto. A API e a interface preservam os campos de status e frescor; a confiança é rotulada como força do contexto, não probabilidade calibrada.

Os testes reais da rota provaram que a Binance antiga retorna `stale_data` e a Yahoo com uma lacuna retorna `insufficient_coverage`, ambos `HOLD`, com zero autorização de execução. A ligação é funcional nos limites históricos da B16. A auditoria ampla de reconhecimento de padrões avançados, regime, sentimento, votações neurais e decisão BUY/SELL/HOLD/BLOCKED pertence à validação integrada B17; não é declarada concluída aqui. O core já possui `MarketRegimeDetector`, `PatternMemory`, NewsProcessor, VotingSystem e Gates, que serão reutilizados na auditoria da próxima fase.

## Arquivos alterados e módulos reutilizados

A implementação B16 adiciona `core/historical_catalog.py`, `core/persisted_candles.py`, o modelo e migração `b16f4a9c8e21`, os dois scripts Sandbox B16 e `tests/test_b16_frontend_history.py`. As rotas novas estão em `api/routers/market.py`. O frontend foi integrado em `web/index.html`, `web/app.js`, `web/state.js` e `web/styles.css`.

Foram reutilizados `core/candle_analysis.py`, o feature builder de candles existente, a autenticação e database manager existentes, broker virtual, ledger, motor de estratégias, voting system e Gates G1–G12. Foram ajustados `tests/test_client_scope.py` e `tests/test_database_migrations.py` apenas para refletir a revisão aditiva B16 e a adoção proibida da nova tabela; os testes de cofre e ledger foram preservados sem alterar sua lógica.

O teste PostgreSQL B16 passa a declarar explicitamente dependência de `TEST_DATABASE_URL`. Sem o serviço, o skip é identificável e não é apresentado como execução PostgreSQL. A execução final usou o PostgreSQL local autorizado. Os cinco testes opt-in externos continuam deselected; não houve chamadas novas a Binance Mainnet, VPS ou APIs pagas.

## Bloqueadores e segurança

A produção permanece bloqueada: 0 modelos reais promovidos, Testnet externa com instabilidade HTTP451 na B15, VPS ausente, sem soak/latência/throughput/backup-restore. Treinos pesados e validação operacional contínua não foram executados no Sandbox. A B16 não apresenta backtest histórico como lucro nem melhora de performance econômica. Nenhum segredo novo foi gerado e nenhum valor de credencial aparece nos relatórios ou evidências.

## Planejamento da próxima fase

O [plano de validação integrada B17](ENGINEERING_B17_INTEGRATION_PHASE_PLAN.md) organiza o anexo `UpgradeB15-17.txt` sem alterar o escopo concluído da B16. Ele começa com a auditoria das conexões B15, depois decisão inteligente rastreável, estratégias, pipeline virtual e evidências separadas por categoria. A B17 não foi iniciada neste trabalho.

## Limites mantidos e próximo passo

Mainnet, ordens reais, autonomia, promoção neural, deploy e VPS permanecem desabilitados. Os Gates G1–G12 não foram alterados para autorizar execução. O Sandbox serviu para ingestão, treino exploratório e testes de lógica; a próxima fase não foi iniciada neste trabalho.

O estado entregue é B16 consolidado no Sandbox com histórico real no frontend, guardas de downgrade corrigidas e análise restrita à janela visível. A ausência de sinal direcional nas amostras antigas é o comportamento esperado, não falha de renderização.

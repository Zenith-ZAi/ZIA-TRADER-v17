# B14 — Implementação de engenharia, replay real e execução virtual

**Data UTC:** 2026-12-18. **Ambiente:** Sandbox Manus. **HEAD:** `649a763bd8b4c92953850e6cc34e04c7e94fc566`, branch `master`. As alterações B4–B14 permanecem na working tree, sem commit/push/deploy. Nenhum provisionamento VPS, Mainnet, treino pesado ou pedido financeiro real foi executado.

**Decisão:** engenharia local B14 concluída no recorte Sandbox. A integração opt-in com Binance Testnet permanece **BLOCKED_EXTERNAL_REGION** nesta sessão. A produção continua **BLOCKED**, a qualificação dos modelos em VPS continua **PENDING_VPS_TRAINING**, e `production_eligible=false`. A validação de engenharia não equivale à autorização financeira nem à qualificação econômica de modelos.

O código é desenvolvido no Sandbox e os testes de lógica são produzidos no Sandbox. Os dados reais alimentam o replay e a inferência de pesquisa. O treinamento real dos modelos permanece destinado ao futuro ambiente VPS. Segredos locais foram carregados apenas para testes e não foram impressos, versionados ou incluídos nos relatórios públicos.

## 1. Auditoria inicial do repositório

A auditoria identificou backend FastAPI/SQLAlchemy, frontend integrado em `web/`, broker e ledger, Gates G1–G12, registry e artefatos de modelos, schemas PostgreSQL/Redis e testes legados. O inventário da working tree contém **348 arquivos Python, 62 rotas e 12 Gates**. O resultado está em `docs/evidence/b14/baseline_audit.json` e o plano incremental em `docs/ENGINEERING_B14_PHASE_PLAN.md`.

Foram localizados os contratos de execução, as respostas públicas, a autenticação HTTP/WS e os fixtures. PostgreSQL e Redis reais estão disponíveis no ambiente. Nenhum módulo correto foi substituído apenas para reiniciar o desenvolvimento.

## 2. Preservação do baseline B13

O broker virtual determinístico, ledger por conta/fill, fills parciais, cancelamento, stop/TP, sibling cancel, ausência de short spot e bloqueio emergencial foram preservados. O log `docs/evidence/b13_execution_focused.log` registra **13 testes focados aprovados**. Nenhuma mudança da B14 relaxou G11 ou G12.

As correções B14 atendem defeitos concretos: símbolo canônico do broker, campos de saída perdidos no resultado do risco, preservação de IDs, sincronização explícita do caixa virtual, contrato WS/status e expectativas temporais. O trabalho B13 não foi reescrito sem defeito reproduzível.

## 3. Preflight independente dos modelos

`ai/preflight.py` verifica existência, hash, versão, schema de features, dimensões, finitude, faixa de confiança, calibração, repetibilidade e compatibilidade. O relatório JSON é ordenado, canônico e rejeita valores não finitos. Os status possíveis incluem `READY_FOR_SANDBOX_INFERENCE`, `PARTIAL`, `BLOCKED`, `INVALID_ARTIFACT`, `SCHEMA_MISMATCH`, `PENDING_VPS_TRAINING` e `PRODUCTION_BLOCKED`.

| Artefato | Resultado | Interpretação |
|---|---|---|
| Transformer | PENDING_VPS_TRAINING | Regressão sintética de retorno; entrada `[seq_len,1,1]`, saída `[30,1,1]` |
| LSTM | PENDING_VPS_TRAINING | Regressão sintética de retorno; saída `[1,1]` |
| Ensemble ativo | PENDING_VPS_TRAINING | Três classes sintéticas; não qualificado para produção |
| Candidato BTCUSDT B12 | READY_FOR_SANDBOX_INFERENCE | Ensemble real com isotonic; saída `[2,3]`, pesquisa/Sandbox apenas |
| Candidato ETHUSDT B12 | READY_FOR_SANDBOX_INFERENCE | Ensemble real com isotonic; saída `[2,3]`, pesquisa/Sandbox apenas |

Ensemble ativo: `ensemble-25609ee80003-s42-20261210T011826013369Z`. Candidatos: `models/b12_candidates/20261214T200534198483Z/{BTCUSDT,ETHUSDT}`. SHA-256 do calibrador BTC: `2e0aad16de97d13265652d0cbef10c234ce394043baf649579a4985d900d1c54`. Todos os artefatos mantêm `production_eligible=false`.

O preflight valida contratos de inferência, não retorno econômico. Artefato ausente, hash divergente, schema incompatível ou calibração inválida não recebe liberação. Evidências: `model_preflight/model_preflight.json` e `market_replay/*_model_observations.json`. Nenhum modelo foi promovido e não há alegação de backtest PnL ou edge.

## 4. Replay de mercado real separado da execução

`core/historical_replay.py` verifica ordem cronológica, UTC, OHLCV, duplicidade, intervalos, hash e fechamento do candle anterior ao `as_of`. Indicadores, regime e volatilidade são calculados usando somente o prefixo causal disponível. O warmup utiliza o prefixo completo anterior, corrigindo a antiga falha em que o aquecimento dos indicadores truncava sua janela.

| Fonte | Janela | Resultado | Fechados/visíveis | Features válidas | Limitação |
|---|---|---|---|---|---|
| Yahoo Finance BTC-USD | Últimas 120 barras de 720 | PARTIAL | 120/120 | 120 | USD como proxy; dois intervalos irregulares no dataset completo |
| Arquivo Binance BTCUSDT 1h | Últimas 120 barras certificadas | PASSED | 120/120 | 87 | Warmup de indicadores; arquivo histórico, não snapshot ao vivo |

CSV API SHA-256: `22b5b69c45fee2ca26f40cdc79c2e8e832e8fd187b4eefcd3281d5874bc381e6`. CSV Binance derivado SHA-256: `2989cbeee6bd9c7f100d0633ec00684bb626ed2c40bd993afa832df0bd11b489`. Manifesto: `data/replay/b14/manifest.json`.

O arquivo Binance completo possui 34.319 linhas, um gap e cobertura 0,999971. Manifesto: `data/manifests/binance_spot_1h_2022-01_2025-11.json`. Os gaps não foram interpolados. O dataset do replay, as previsões e o ledger são identificados separadamente.

`execution_mode=real_market_replay_only` é distinto de `research_inference_only` e `simulated_virtual_execution_only`. Spread e profundidade de book históricos não foram medidos; `spread=null` permanece explícito. Volume OHLCV não é profundidade executável. Alpha Vantage falhou autenticação e Yahoo foi a fonte alternativa efetivamente utilizada. Os testes temporais calculam candles fechados pelo `as_of`, sem hardcode que expire na passagem do dia.

## 5. Execução virtual e ciclo de vida

O fluxo exercitado é sinal/contexto autorizado → validação → criação explícita → Gates → broker virtual → fill → posição → ledger → P&L. `simulated=true` e `execution_mode=simulated` permanecem explícitos. Uma submissão não é tratada como fill; o fill exige evento aceito.

O lifecycle controlado realiza entrada limit de 0,1 BTC a 100 USDT com taxa 0,001. O caixa virtual vai de 10000 para **9989,99**. Um cenário separado marca 110 para demonstrar PnL não realizado de 1,0. A saída controlada ocorre a 105 para evitar disparar antecipadamente o OCO: movimento bruto 0,5, taxas totais 0,0205, PnL realizado líquido **0,4795** e caixa final **10000,4795**. O ledger coincide com o caixa; posição e ordens abertas terminam zeradas; reconciliação termina `ok`.

Evidência: `virtual_execution/lifecycle.json`. Os valores são financeiros virtuais, não fills da exchange real. O ciclo B13 de fills parciais e proteções continua coberto pela regressão focada.

## 6. Broker e ledger integrados

O broker preserva símbolos canônicos, IDs de conta/ordem/fill, idempotência, duplicidade, fills parciais, taxas e cancelamento terminal. O resultado de saída preserva symbol, action, quantity, price, order_type, client_order_id e risk_validation. Sem gerador de ID, o manager usa fallback criptográfico seguro; quando disponível, conserva o ID do payload ou do risco.

A sincronização do caixa ocorre somente depois de um fill virtual explícito. Falhas de sincronização são reportadas e o próximo envio é bloqueado por G12. Não há rollback fictício de fill já confirmado. A reconciliação local usa o período de risco e saldo da conta persistida, sem mascarar divergência com um saldo legado fixo.

Os testes validam caixa, posições, PnL realizado/não realizado, fees, cancelamento, short spot, divergência crítica e recuperação após reconstrução. O reconhecimento de PnL separa o não realizado da movimentação de caixa. A evidência integrada está em `virtual_execution/lifecycle.json`; contratos de broker/ledger são cobertos por B13 e pelos grupos E/F/J da B14.

## 7. Matriz de integração G1–G12

`execution/trading_gates.py` retorna `GateReport` contendo `GateResult(gate_id, passed, status, reason, details)`. A saída inclui fase, ação efetiva, gate bloqueante, motivos e horário. O backend é a camada autoritativa de entrada, saída, confirmação e pré-envio.

| Gate | Validação | Bloqueio verificado |
|---|---|---|
| G1 | Startup/conexão inicializados | Runtime/conexão ausente |
| G2 | Cotação, timestamp, validade e integridade | Preço inválido ou cotação antiga |
| G3 | Sinal, quantidade, ação e autorização interna de IA | Campos inválidos ou sinal não validado |
| G4 | Aprovação de conjunto e versões dos três modelos | Aprovação/versões ausentes |
| G5 | Votação coerente e confiança mínima | Divergência ou baixa confiança |
| G6 | Decision Snapshot confirma a ação | Evidência ausente ou divergente |
| G7 | RiskAI, limites e risco de período | Violação de risco |
| G8 | Conta persistida, saldo e tenancy single | Conta/saldo indisponível; multi-tenant recusado |
| G9 | Fonte, modo e flags de autorização | Execução não autorizada |
| G10 | Posição spot persistida, sem short | Venda sem posição |
| G11 | Kill switch e estado de emergência | Bloqueio global/conta/configuração |
| G12 | Reconciliador e ledger verificáveis | Divergência crítica ou recuperação incompleta |

A matriz controlada obtém **12/12 casos aprovados**, com baseline contendo exatamente G1–G12. G4–G12 possuem casos isolados. G8 também aciona o drawdown de G7 porque saldo zero é uma falha econômica legítima. O caso G10 é isolado ajustando voto/snapshot para sell. Condições não verificáveis falham fechadas; `_ensure_execution_ready` exige reconciliação `ok`.

A matriz prova enforcement em dublês controlados, não qualifica um modelo econômico real. IA é explicitamente autorizada apenas no cenário controlado. Evidência: `gate_integration/matrix.json`.

## 8. Integração frontend/backend

Novas rotas: `GET /system/status`, `GET /models/preflight` e `POST /order/cancel`. O snapshot autoritativo inclui conta, posições, flags, modelos, Gates, broker, ledger e disponibilidade de execução virtual. Não inventa disponibilidade quando o manager ou broker está ausente. `balances_verified_remotely=false` e `real_exchange_fills=false` permanecem explícitos.

WS `/ws/dashboard` autentica header Bearer ou primeira mensagem JSON efêmera `type=auth`, `schema_version=b14_ws_auth_v1`, antes de `accept`. Mensagens posteriores não trocam a identidade. Query token permanece recusado por padrão; a interface B14 não depende desse caminho legado. HTTP e WS compartilham o mesmo snapshot, e `AUTH_MODE=database` é suportado.

O frontend usa token em memória, sem localStorage/sessionStorage, reconexão exponencial limitada a 30 s com jitter, fallback por polling e exibição dos modelos/Gates/broker/ledger. Inclui loading, erros, cancelamento e ownership. Confirmação e token não são incluídos em payloads públicos. BUY/SELL/HOLD exibido deriva da resposta backend; o frontend não substitui sinal ou autorização.

Foram validados schemas, autenticação, ownership, duplicidade, confirmação, cancelamento e autorização cruzada. O teste do primeiro frame usa ASGI direto para evitar o busy-spin do Starlette TestClient antes da primeira mensagem. A checagem JS é determinística e inclui verificação do código; **não houve interação browser E2E**. Evidência: `frontend_backend/contract.json`. Browser, TLS/proxy, reconexão sob carga e latência VPS seguem pendentes.

## 9. Testes focados A–J e regressão

| Grupo | Cobertura |
|---|---|
| A | Preflight real, regressão neural, calibração, hash/artefato inválido |
| B | Datasets reais, UTC/ordem/hash/OHLCV, duplicidade, gaps, ausência de futuro |
| C | Decisões inválidas, sinal e posição ausentes |
| D | Baixa confiança, divergência, risco e autorização |
| E | Broker/ledger, caixa, divergência crítica, short bloqueado |
| F | Entrada, PnL não realizado/realizado, saída, fees, proteção e reconciliação |
| G | Rotas, schemas, ownership, confirmação, duplicidade e cancelamento |
| H | Snapshot HTTP/WS, schema, rejeição e primeiro frame |
| I | Token inválido/ausente, query recusada, autorização e ownership |
| J | IA controlada, Gates, fill virtual e recuperação persistida após reconstrução |

Resultados focados persistidos: `regression/b14_focused_final.log` — **19 passed, 0 skipped**; `regression/focused_baseline_b14.log` — **95 passed, 0 failed, 0 skipped**, abrangendo B13/B7/B8/B6/B9/B14. Não há skip que esconda falha funcional B14.

A regressão completa final é executada com PostgreSQL/Redis reais e variáveis de teste explícitas. Contagem final, versão e resultado estão em `regression/full_suite_final.log` e `regression/final_status.json`. Os contratos legados de dashboard, status, fixtures e WS foram atualizados para o envelope autoritativo B14; nenhuma falha de autenticação foi convertida em teste ignorado.

A execução final local obteve **813 passed, 0 failed, 0 skipped e 4 deselected**, documentada em `regression/full_local_suite_final.log`. As quatro exclusões são testes opt-in de integração externa Binance Testnet. A tentativa anterior com esses testes e os contratos legados inclusos teve 812 passed e 5 failed. A falha de dashboard foi corrigida; as quatro falhas restantes são de acesso externo, registradas em `regression/full_suite_final.log` e `regression/external_testnet_blocked.json`.

Sonda pública sem credenciais obteve HTTP 451 com `restricted_location` em `https://testnet.binance.vision/api/v3/time`. O teste de user-data terminou `InvalidStatus`. Não houve uso de proxy, Mainnet ou tentativa de contornar a região. A evidência histórica B11 de Testnet aprovada não foi transferida automaticamente para esta sessão. As capacidades offline/controladas B14 permanecem separadas dessa restrição.

## 10. Arquivos criados e alterados

Adicionados: `ai/preflight.py`, `core/historical_replay.py`, `scripts/sandbox/b14_evidence.py`, `scripts/sandbox/b14_final_evidence.py`, `tests/test_b14_integration.py`, `web/state.js`, relatório/plano B14, manifests/datasets de replay e `docs/evidence/b14/*`.

Alterados: `api/application.py`, `api/dependencies.py`, `api/middleware.py`, `api/routers/{operations,engines}.py`, `api/runtime_services.py`, `config/{settings,startup_validation}.py`, `core/{engine,sniper_engine,decision_snapshot,reconciliation}.py`, `database.py`, `database_manager.py`, `execution/{binance_adapter,exchange_connector,execution_engine,mainnet_adapter,oco_manager,order_manager,position_manager,simulated_execution,trading_gates}.py`, `learning/model_registry.py`, `ai/ensemble_model.py`, `risk/risk_ai.py`, `security/jwt_utils.py`, frontend e testes legados de factory/WS/safety/execução/migração/model registry/startup.

`git status` e `git diff --stat` são a fonte exata da working tree B4–B14. Dependências existentes pandas/numpy/scikit-learn atendem ao replay; Node é usado para testes JS. Os testes não instalam pacotes nem baixam modelos. `requirements.lock` e o manifesto Binance pertencem à working tree B4–B14 já existente.

## 11. Limitações conhecidas

Yahoo é proxy USD, não equivalente à execução Binance. Gaps permanecem explícitos. Book completo, spread real e volume executável não estão disponíveis nas janelas de API; volume histórico não substitui profundidade.

O broker não inclui slippage estocástico por profundidade, regras reais de lotes ao vivo, latência de rede ou falhas de processo. Os testes controlados usam execução limit e fees determinísticas. O snapshot mantém capacidade virtual, não saldo remoto.

Transformer/LSTM/Ensemble ativos são regressões sintéticas, não classificadores treinados em dados reais. Candidatos isotonic são research-only. Dublês de risco/persistência validam contratos, não um modelo econômico real. A reconciliação B14 usa estado local/virtual, não polling remoto da exchange.

Frontend foi validado por APIs e JS determinístico, não browser E2E. Não houve soak/load/stress, TLS real em nuvem, backup-restore, recuperação de desastre ou benchmark VPS. Nenhum modelo tem qualificação econômica OOS para promoção.

## 12. Blockers restantes

Produção permanece BLOCKED; há **0 modelos reais promovidos**. Live e Mainnet não estão autorizados. Multi-tenant não foi implementado e `TENANT_MODE=multi` é recusado. Browser E2E, soak/latência/backup e qualificação dos modelos reais seguem ausentes. Políticas IAM/KMS reais dependem das permissões efetivas da conta.

Quatro testes opt-in de Binance Testnet estão externamente bloqueados por HTTP 451/região e falha de aceitação de user-data. A credencial real de Testnet não foi declarada validada nesta sessão. Essas falhas não foram convertidas em skips ou aprovação condicional. Elas devem ser reexecutadas em VPS/região autorizada antes de atualizar a qualificação operacional de Testnet.

O relatório não declara prontidão financeira de produção nem contorna falhas com mocks de mercado, fixtures que aprovam gates indevidamente ou relaxamento de autorização.

## 13. Prontidão para migração VPS

A migração deve levar PostgreSQL/Redis persistentes, TLS/reverse proxy, rede restrita, identidade/cofre com privilégios mínimos, observabilidade, backup/restore, modelo treinado real e validação OOS independente. O primeiro ciclo deve ser shadow/paper, sem ordens, seguido de reconciliação remota e soak antes de considerar qualquer ativação financeira.

A B14 entrega os contratos e o snapshot operacional necessários ao frontend e à operação controlada. Nenhuma VPS foi provisionada nesta fase. A segurança real da conexão em nuvem permanece pendente de configuração e testes no ambiente final.

Flags padrão mantidas: `ENVIRONMENT=development`, `AUTH_MODE=demo`, `BINANCE_MODE=simulated`, `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`, `LIVE_KILL_SWITCH=true`, `SHADOW_MODE_ENABLED=true`, `AUTONOMOUS_TRADING_ENABLED=false`, `NEURAL_MODELS_ENABLED=false`, `MANUAL_TRADING_ENABLED=false`, `AUTO_START_ENGINES=false`, `ORDER_MANAGER_MODE=manual`, `TENANT_MODE=single`, `OCO_ENABLED=true`.

## 14. Recomendação para a próxima fase

A próxima unidade é **B15 VPS shadow/paper + treino neural real de classificação de três classes**, sem promoção automática. Substituir as regressões sintéticas, qualificar modelos em validação/teste OOS, medir Brier/ECE/BSS/F1 e retorno líquido, validar rede/cofre/certificados, executar browser E2E e soak/backup.

A ativação em corretoras/exchanges deve ocorrer somente após essas qualificações e aprovação humana. A B14 encerra o recorte de engenharia Sandbox sem habilitar execução financeira.

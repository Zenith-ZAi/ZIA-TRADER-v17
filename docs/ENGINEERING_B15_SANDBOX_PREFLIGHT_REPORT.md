# B15 — Sandbox Credentials and External Data Preflight

**Data UTC:** 2026-12-21. **Ambiente:** Sandbox Manus. **HEAD:** `649a763bd8b4c92953850e6cc34e04c7e94fc566`. B4–B15 permanecem na working tree, sem commit, push, deploy ou execução financeira real.

**Decisão:** preflight aprovado para engenharia Sandbox. As sete referências exigidas estão disponíveis. Os dez checks externos/locais passaram. A conexão autenticada da Binance Spot Testnet retornou HTTP 200, sem envio de ordens. A regressão posterior observou duas respostas HTTP 451 intermitentes, mantidas como bloqueio externo separado. Produção continua **BLOCKED**; nenhum modelo real foi promovido.

## 1. Preservação da B14

A B14 finalizou preflight independente dos modelos, replay causal sobre dados históricos reais, execução virtual e integração backend/frontend. A matriz controlada dos Gates G1–G12 atingiu 12/12. As evidências da B14 continuam em `docs/evidence/b14/`. Nenhum componente validado de broker, ledger, risco, autorização ou reconciliação foi reescrito nesta fase.

O fechamento local da B14 registrava 813 testes aprovados com quatro opt-in Testnet excluídos por restrição geográfica. O preflight B15 verificou novamente a Testnet sem proxy, redirecionamento ou bypass e obteve HTTP 200. Duas execuções posteriores retornaram HTTP 451. A evidência `testnet_regression_blocked.json` preserva a alternância e não converte a restrição em validação de credencial aprovada.

## 2. Disponibilidade mascarada das credenciais

A auditoria comparou equivalência entre as referências protegidas já existentes e os anexos, sem exibir valores. As referências Testnet, AWS/KMS estavam presentes e equivalentes. As referências CoinGecko e Alpha Vantage ausentes foram incorporadas ao arquivo protegido `~/.zia/b4.env`, com permissão `0600`. Nenhuma nova chave foi gerada; Binance, KMS e AWS existentes foram preservados.

| Referência | Disponibilidade | Resultado de uso |
|---|---|---|
| `BINANCE_TESTNET_KEY` | Configurada | GET de conta aprovado, HTTP 200 |
| `BINANCE_TESTNET_SECRET` | Configurada | Assinatura HMAC aceita |
| `ZIA_AWS_KMS_KEY_ID` | Configurada | Chave ativa, ARN correspondente |
| `AWS_ACCESS_KEY_ID` | Configurada no ambiente | Credencial AWS resolvida |
| `AWS_SECRET_ACCESS_KEY` | Configurada no ambiente | Leitura KMS autorizada |
| `ALPHA_VANTAGE_API_KEY` | Configurada | Série diária SPY disponível |
| `COINGECKO_API_KEY` | Configurada | Contexto BTC/USD disponível |

Os valores não aparecem no relatório, evidências ou saídas consolidadas. O campo público contém somente `available` e `masked=***configured***`. Não há geração automática ou rotação executada.

## 3. Conectividade e classificação de dados

| Check | Evidência | Resultado |
|---|---|---|
| Conta Binance Testnet | GET `/v3/account`, sem POST ou pedido | PASSED, HTTP 200, permissões verificadas |
| Horário público Binance | `data-api.binance.vision/api/v3/time` | PASSED, HTTP 200 |
| Candles públicos Binance | 35 solicitados; 34 fechados válidos | PASSED, volume reportado, preview sem persistência |
| WebSocket público | `wss://data-stream.binance.vision/ws/btcusdt@trade` | PASSED, frame trade com preço positivo |
| Alpha Vantage | Série diária SPY, 30 linhas válidas | PASSED, referência diária; não cripto/Testnet |
| CoinGecko | Contexto agregado BTC/USD | PASSED, preço positivo; não candle executável |
| Notícias públicas | RSS financeiro Bitcoin/ETF | PASSED, 100 manchetes disponíveis; corpo omitido |
| PostgreSQL | `SELECT 1` no banco configurado | PASSED, conexão persistente |
| Redis | `PING` e leitura de keyspace | PASSED, conexão persistente |
| AWS/KMS | Metadados somente leitura | PASSED, chave `Enabled`, ARN correspondente |

**Dados sintéticos:** fixtures determinísticos usados em testes de falha, anatomia e cenários de risco. Eles não são classificados como evidência de mercado.

**Dados históricos reais:** arquivo Binance certificado e CSV histórico de API. Replay e análise preservam UTC, fechamento anterior ao `as_of`, hash e ausência de interpolação.

**Mercado público ao vivo:** snapshot REST, volume e frame público de trade. A evidência comprova disponibilidade da fonte, não ordens executadas.

**Ordens simuladas:** broker virtual, fills e ledger separados do replay. **Ordens Testnet:** nenhuma foi enviada nesta fase; houve somente GET de conta. **Produção:** desativada; Mainnet não utilizada.

## 4. Refinamento da análise de velas

`core/candle_analysis.py` acrescenta uma leitura causal e explicável às dez features existentes do Core: retornos, corpo, range, volume, EMA 12/26, RSI 14, MACD e ATR 14. As features são calculadas sobre o prefixo permitido, não sobre séries futuras.

A análise inclui direção/corpo e pavios da vela, doji, engulfing, martelo e estrela cadente condicionados ao contexto. Os padrões têm `directional=false` e `requires_confirmation=true`; não geram autorização por conta própria. Breakouts com pavio de retorno permanecem explicitamente não confirmados.

Indicadores contraditórios retornam HOLD. Volume ausente/zero, histórico insuficiente, duplicidade, OHLC inválido, NaN, timeframe desconhecido e dados obsoletos são reportados com status explícito, sem sinal inventado. Candle aberta é removida. A análise sempre retorna `execution_authorized=false`, `production_eligible=false` e `orders_sent=0`.

A evidência percorreu 120 velas fechadas de cada fonte, sempre fornecendo o prefixo anterior completo:

| Fonte histórica | Contraditórios | Neutros | Confluentes | HOLD | Autorização de execução |
|---|---:|---:|---:|---:|---:|
| Yahoo API, proxy USD | 76 | 42 | 2 | 118/120 | 0 |
| Binance, arquivo certificado | 23 | 62 | 1 | 119/120 | 0 |

A janela Binance contém 34 eventos com histórico insuficiente para o mínimo de 35 barras; eles permanecem HOLD. O resultado demonstra cautela e integridade de cálculo, não um backtest, retorno ou edge. Padrões, fees e contexto de candles não autorizam ordens.

Nova rota: `GET /market/candles/analysis?symbol=BTC/USDT&timeframe=1h&source=binance_public&limit=100`. É autenticada, somente leitura e consulta candles previamente persistidos. Retorna proveniência declarada e não certifica automaticamente a origem do fixture; a proveniência de dataset real permanece externa à string de source. Erros de banco não expõem DSN ou senha. Limites permitidos: 35–500 velas.

## 5. Segurança e falhas fechadas

O cliente HTTP dos checks usa TLS do ambiente, sem proxy, sem redirecionamento e sem uso de Mainnet. Somente fontes autorizadas foram chamadas. Nenhuma rota de envio de ordem foi exercitada. Live trading, autonomia, Mainnet e kill switch permanecem desligados/ativos conforme a política anterior.

O relatório de credenciais omite valores, DSNs, chaves e tokens. CoinGecko usa header para a referência; a evidência omite corpo e query. O collector Alpha omite mensagens textuais do provedor que poderiam revelar detalhes da conta. A validação Testnet retorna apenas status, códigos, latência e escopo de permissão.

As referências foram enviadas no conteúdo da conversa. O armazenamento local usa arquivo protegido, fora do repositório. Para qualquer exposição posterior desses anexos fora deste ambiente, a recomendação é revogar/rotacionar pela plataforma correspondente e atualizar o arquivo protegido; não solicitar segredos em chat comum. Nenhuma rotação automática foi executada.

## 6. Testes, diagramas e evidências

Os testes B15 cobrem causalidade, validação de volume/OHLC/NaN, candles abertas, frescor, timezone, contradição de indicadores, anatomia, API autenticada, parâmetros, leitura de arquivo real com relógio controlado, ausência de ordens e relatório mascarado.

Resultados finais: preflight **10 passed**; B15 **17 passed, 0 failed, 0 skipped**; consolidado B13–B15/API **104 passed**; regressão local **832 passed, 0 failed, 0 skipped, 2 deselected**. A execução que incluiu os opt-in teve **830 passed e 4 failed**: duas falhas locais foram corrigidas, e duas permaneceram como bloqueio externo Testnet HTTP451. Logs: `docs/evidence/b15/full_suite_final.log`, `full_local_suite_final.log`, `focused_consolidated.log`, `b15_candle_focused.log` e `final_status.json`. Os quatro resultados são distinguidos; não há skip que esconda falha funcional.

Os diagramas lógicos e de credenciais foram renderizados:

![Fluxo de dados e autorização B15](evidence/b15/b15_data_and_logic.png)

![Estados de credencial e preflight](evidence/b15/b15_credential_states.png)

Fontes: `docs/B15_DATA_AND_LOGIC.mmd` e `docs/B15_CREDENTIAL_STATES.mmd`.

Evidências de credenciais e conectividade: `docs/evidence/b15/credential_status.json`, `connectivity.json`, `data_classification.json` e `summary.json`. Análise: `yahoo_api_historical_proxy_candle_analysis.json` e `binance_historical_archive_candle_analysis.json`. Todos os checks foram reexecutados após as correções finais.

## 7. Configurações ausentes e limites operacionais

Não faltam as sete referências necessárias ao preflight atual. Não foi configurada uma API autenticada de sentimento financeiro com contrato de produção; os 100 headlines públicos não validam a qualidade de sentiment ou o News Shock Gate. Chaves adicionais para provedores como NewsAPI, Finnhub ou Marketaux não são necessárias para esta entrega e só devem ser configuradas mediante autorização do usuário.

O mercado público e Alpha Vantage têm limites de plano, rate limits e possíveis falhas. A B15 fez chamadas pequenas; não mediu throughput, soak, estabilidade por horas ou recuperação sob carga. Redis/PostgreSQL foram verificados localmente, não em host VPS persistente.

A reconciliação continua local/virtual. Não há confirmação de ordens Testnet, fills remotos ou histórico remoto de saldo. Modelos Transformer/LSTM/Ensemble reais não foram treinados nem promovidos. A Testnet conta aprovada não é qualificação econômica nem aprovação live.

## 8. Prontidão B15 e blockers

**B15_SANDBOX_READINESS: PASSED** para referências autorizadas, mercado público, histórico, volume, indicadores, contexto de notícias e feedback de execução simulada. **TESTNET_STABILITY: BLOCKED_EXTERNAL_REGION_INTERMITTENT**; **PRODUCTION_BLOCKED / PENDING_VPS_QUALIFICATION** permanecem.

Permanecem bloqueios de sentimento qualificado, estabilidade Testnet, ordem/fill Testnet controlado, VPS shadow/paper, TLS em nuvem, soak/latência/throughput, backup/restore, browser E2E, qualificação OOS dos modelos e autorização humana live. O GET autenticado inicial aprovado não demonstra disponibilidade sustentada da Testnet.

A próxima unidade é um ciclo Testnet controlado com limites revisados, sem produção/Mainnet, seguido de shadow/paper VPS e qualificação neural OOS. A engenharia Sandbox e os dados reais utilizados não são declarados prontidão de produção.

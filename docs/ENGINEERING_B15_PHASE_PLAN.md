# B15 — Plano e worklog de engenharia Sandbox

**Data:** 2026-12-21. **Base:** B14 preservada; HEAD Git `649a763`, alterações B4–B15 não commitadas. **Ambiente:** development, Binance simulated, live/Mainnet desligados.

## Objetivo

Executar preflight de credenciais e conectividade, testar as APIs autorizadas, distinguir dados reais/sintéticos/execuções, refinar a leitura causal de candles/indicadores e documentar limites de prontidão. A aprovação do preflight é condição para prosseguir com os testes controlados; produção não faz parte desta fase.

## Auditoria inicial

O Settings não declara `BINANCE_TESTNET_KEY/SECRET` como atributos próprios; os testes reais e o preflight devem lê-las do ambiente. O Settings declara `ALPHA_VANTAGE_API_KEY` com alias `Alphavantage_API_KEY`, e `COINGECKO_API_KEY`. A configuração AWS/KMS já era resolvida pela credencial do ambiente. O preflight inicial revelou esses nomes concretamente, sem expor valores.

As referências protegidas em `~/.zia/b4.env` foram comparadas às referências autorizadas anexadas. Binance/AWS/KMS estavam presentes e equivalentes. Somente Alpha Vantage e CoinGecko faltantes foram incorporadas ao cofre local, mantendo permissão `0600`. Nenhuma chave nova foi gerada. Segredos não foram impressos no terminal consolidado, relatório ou evidências.

A auditoria de candles encontrou features EMA/RSI/MACD/ATR já existentes, coletor público REST, fluxo somente leitura e separação virtual/real da B14. Não houve reescrita de broker, ledger, G1–G12, risco ou reconciliação.

## Incrementos

1. Criar preflight reproduzível e mascarado com checks de tempo público, conta Testnet GET, candles, WebSocket trade, Alpha Vantage, CoinGecko, RSS, PostgreSQL, Redis e KMS.
2. Guardar status de credenciais e classificação de dados independentemente das transações virtuais.
3. Implementar leitura causal de anatomia, padrões e indicadores com falha fechada e sem autorização de execução.
4. Adicionar API somente leitura de candles persistidos, com autenticação, limites, fonte autorizada e erros sanitizados.
5. Criar testes B15 de causalidade, frescor, candle aberta, UTC, volume, OHLC/NaN, duplicidade, contradição, padrões, API e mascaramento.
6. Renderizar diagramas lógicos e de credenciais, reexecutar evidência real e regressão focada/completa.
7. Registrar resultados reais e blockers; declarar apenas engenharia Sandbox, não prontidão de produção.

## Decisões

A chave CoinGecko é enviada no header, não na query pública. O Alpha Vantage só é usado como referência diária autorizada, não como candle cripto executável. O preflight Testnet executa apenas GET de conta. Nenhum proxy, bypass geográfico, redirecionamento ou endpoint Mainnet é utilizado.

A análise de candles considera frescor pelo **fechamento**, não pela abertura da vela. Uma vela aberta não é usada. Dados inconsistentes são bloqueantes, sem remoção silenciosa ou interpolação. Padrões são contexto não direcional; o score não é probabilidade calibrada, backtest ou autorização.

## Estado de entrega

Ver `ENGINEERING_B15_SANDBOX_PREFLIGHT_REPORT.md` para o relatório final, `docs/evidence/b15/*` para JSON/logs e o tracker para contagem final da regressão. Os testes de credenciais externos permanecem opt-in; a execução desta sessão carregou somente o cofre local protegido.

## Resultado final — 2026-12-21 UTC

Preflight **10 passed**. B15 **17 passed**. Consolidado **104 passed**. Local **832 passed, 0 failed, 0 skipped, 2 deselected**. Suíte com opt-in **830 passed/4 failed**, com duas falhas locais corrigidas e duas externas HTTP451 mantidas. Testnet alternou HTTP200 e HTTP451; estabilidade não qualificada. Nenhum modelo real promovido; produção BLOCKED. Causalidade de velas verificada em 240 observações históricas (120 Yahoo/120 Binance), sem autorização de execução nem alegação de PnL/edge.

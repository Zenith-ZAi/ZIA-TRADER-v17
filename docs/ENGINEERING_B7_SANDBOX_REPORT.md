# ENGINEERING B7 — SANDBOX REPORT

Data: 2026-12-11 (UTC) · Ambiente: Manus Sandbox `sandbox:root:SA6pCdyQFvRt3QNtDCcgH9`
· Repositório: `/home/ubuntu/work/ZIA-TRADER-v17` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem financeira real.

## 1. Fases anteriores consolidadas

A B7 não começou do zero. Antes de alterar o Sandbox, o estado herdado foi
auditado em `docs/ENGINEERING_B7_INITIAL_AUDIT.md` e confrontado com os
relatórios das fases anteriores.

| Fase | O que ficou consolidado | Estado herdado |
| --- | --- | --- |
| B1 | Dataset público Binance Spot, BTCUSDT e ETHUSDT, timeframe 1h, 2022-01 a 2025-11, 94 arquivos mensais, 34.319 barras por símbolo, cobertura 0,999971, manifesto e hashes SHA-256 | Dados reais certificados; 1 gap conhecido por símbolo |
| B2 | Homologação Spot Testnet, compra/venda `FILLED`, saldo e reconciliação | Testnet aprovada; Demo bloqueada por região (HTTP 451) |
| B3 | Cofre AWS KMS, envelope encryption, contexto de credencial e fail-closed | KMS real validado; nenhuma credencial em claro no repositório |
| B4 | Identidade, sessões, refresh rotativo, MFA, credenciais por usuário, RLS, gate live, WebSocket user-data e rate limit Redis | 677 testes na época; live bloqueado por política |
| B5 | Motor de decisão, HOLD auditável, Transformer/LSTM/Ensemble sintéticos ativos, ledger de posições, P&L, risco por período, kill switch e Testnet 12/12 | 714 testes; artefatos neurais sintéticos com `production_eligible=false` |
| B6 | Treino real em BTCUSDT/ETHUSDT, 8 épocas, seed 42, split 60/20/20 com purge/embargo 3, reprodutibilidade e runtime check | 725 testes; **0/6 modelos reais qualificados**; nenhum artefato promovido |

A B6 é a referência mais importante para a B7: a engenharia de treino e os gates
foram concluídos, mas a validação fora da amostra não encontrou edge. O runtime
seguiu com os três artefatos sintéticos da B5. A B7 não podia “resolver” essa
ausência promovendo um modelo reprovado; o objetivo passou a ser provar que o
Sandbox executa a pilha real de ponta a ponta, com dados reais, limites claros e
fail-closed.

## 2. Objetivo e limites da B7

A B7 foi tratada como **desenvolvimento e validação funcional**, não produção.
O escopo executado foi:

- inspecionar recursos, dependências, banco, cache, permissões e configuração;
- integrar frontend e backend aos contratos existentes;
- validar o ciclo Market data → Signal → Model voting → Decision Snapshot →
  Risk → OrderManager → exchange simulada → Position → Ledger → Audit;
- executar experimento neural limitado com dados B1, sem promoção;
- rodar regressão completa e documentar evidências;
- preparar o projeto para treino e operação no VPS.

Ficaram explicitamente fora do escopo: soak de 24–72 h, stress pesado,
concorrência em larga escala, treino neural ilimitado, provisionamento de
infraestrutura externa, deploy, Mainnet e ordens reais.

## 3. Auditoria do ambiente

| Item | Resultado |
| --- | --- |
| CPU | 6 vCPU Neoverse-N1 (aarch64) |
| Memória | 23,84 GiB reportados pelo host no harness; aproximadamente 9,2 GiB disponíveis na auditoria inicial |
| Disco | 33,51 GiB livres no início da validação |
| Python | 3.12.3, `.venv` do projeto |
| Node.js | v22.23.4 |
| GPU | ausente; PyTorch CPU |
| PostgreSQL | 16, aceitando conexões em `127.0.0.1:5432`, banco `zia_test` |
| Redis | 7, resposta `PONG`, backend persistente no teste funcional |
| Dependências | 127 pacotes instalados, `pip check` sem conflitos |
| Docker | presente desde a B5, com limitação de rede do Sandbox |
| Navegador | binário Chromium presente, mas sem Playwright/Selenium instalados |

Conclusão da auditoria: o Sandbox é adequado para validação funcional e
experimentos curtos, não para treino prolongado. A ausência de GPU e a memória
limitada determinam threads, épocas, amostras e duração reduzidas.

## 4. Configuração efetiva

As flags de segurança foram conferidas antes e depois da execução:

| Flag | Valor |
| --- | --- |
| `LIVE_TRADING_ENABLED` | `False` |
| `LIVE_MODE` | `False` |
| `LIVE_KILL_SWITCH` | `True` |
| `SHADOW_MODE_ENABLED` | `True` |
| `NEURAL_MODELS_ENABLED` | `False` |
| `AUTO_START_ENGINES` | `False` |
| `MANUAL_TRADING_ENABLED` | `False` por padrão; `True` somente no harness de teste |
| `ORDER_MANAGER_MODE` | `manual` |
| `BINANCE_MODE` | `simulated` |
| `MARKET_DATA_INGESTION_ENABLED` | `False` por padrão |
| `MARKET_DATA_BINANCE_PUBLIC_ENABLED` | `False` por padrão |
| `DATABASE_URL` | SQLite padrão; PostgreSQL usado na suíte via `TEST_DATABASE_URL` |

O harness funcional habilita manual trading e ingestão pública apenas no
processo de teste, com exchange simulada, SQLite temporário e credenciais
geradas em runtime. Nenhum segredo foi lido, impresso ou persistido nos
relatórios.

## 5. Ajustes realizados no Sandbox

### 5.1 Frontend estático servido pelo backend

O repositório não tinha frontend. Em vez de introduzir uma arquitetura
duplicada, foi criado um cliente estático leve em `web/`, servido pela própria
aplicação FastAPI:

- `web/index.html`, `web/styles.css`, `web/app.js`;
- `api/frontend.py` com `FileResponse` para `/ui`, `/ui/` e `/ui/{path:path}`;
- bloqueio de path traversal e `Cache-Control: no-store`;
- inclusão do router em `api/application.py`.

O token fica somente em memória JavaScript. Não há `localStorage` nem
`sessionStorage`.

### 5.2 Feed sintético válido e reproduzível

`execution/exchange_connector.py` passou a gerar candles OHLCV válidos, com
cadência por timeframe (`1m` a `1d`), `high >= max(open, close)`,
`low <= min(open, close)`, volume não negativo e seed configurável
`SIMULATED_DATA_SEED` (default 42). Isso elimina candles incoerentes que
poderiam mascarar falhas de análise.

### 5.3 Saída manual pelo OrderManager

`execution/order_manager.py` foi corrigido para permitir `submit_exit` com
`source="manual"` somente quando `MANUAL_TRADING_ENABLED=true` e o modo é
manual. A venda manual de posição persistida em `/order` gera uma pendência
`kind="exit"` e é confirmada pelo mesmo `/order/confirm`, sem criar exposição
nova. O caminho de execução continua sendo o `_execute` existente; não foi
criada rota alternativa.

## 6. Validações executadas

| Validação | Resultado | Evidência |
| --- | --- | --- |
| Smoke funcional com runtime real, exchange simulada, SQLite, Redis e UI | **25 PASSED, 0 FAILED, 0 SKIPPED; PASSED** | `docs/evidence/b7_functional_validation.json` |
| Integridade dos datasets B1 + probe público Binance | **3 PASSED, 0 FAILED, 0 SKIPPED; PASSED** | `docs/evidence/b7_data_integrity.json` |
| Experimento neural limitado, BTCUSDT, 2 épocas | `PARTIALLY_COMPLETED`; nenhum modelo promovido | `docs/evidence/b7_model_experiment.json` |
| Regressão completa final | **726 passed, 8 skipped, 0 failed** em 123,28 s | `ENGINEERING_B7_TEST_EVIDENCE.md` |
| Testes focados B7 | **19 passed** | `tests/test_b7_frontend_api.py`, `tests/test_b7_simulated_feed.py`, `tests/test_final_safety_gates.py` |

Os 8 skips são condicionais por credenciais: 4 de AWS KMS e 4 de Binance
Testnet. Eles não foram convertidos em sucesso e permanecem documentados como
não exercitados nesta execução.

## 7. O que a B7 prova

A B7 prova que o Sandbox consegue:

1. iniciar o runtime real da aplicação sem auto-start de engines;
2. servir o frontend e autenticar o usuário;
3. consultar health, status, mercado e logs;
4. ingerir candles públicos reais da Binance e persistir 19 barras;
5. executar a análise core com feed válido e retornar HOLD auditável;
6. votar fail-closed quando não há modelo aprovado;
7. criar ordem BUY pendente, deduplicar, confirmar e persistir posição;
8. sobreviver a restart com a posição preservada;
9. criar e confirmar venda manual como redução de posição;
10. fechar o ledger completo após a saída.

## 8. O que a B7 não prova

- não prova edge econômico: os modelos reais continuam reprovados;
- não prova operação Mainnet, KMS/Testnet nesta execução, nem soak;
- não prova browser E2E automatizado, pois não há Playwright/Selenium;
- não prova concorrência pesada, fill parcial real ou cancelamento real;
- não prova que o Sandbox substitui o VPS para treino longo.

## 9. Veredito

**B7 funcional: PASSED no Sandbox.** A engenharia de integração e o lifecycle
simulado foram exercitados com evidência real e sem violar os gates. O estado
geral do projeto permanece `PARTIALLY_COMPLETED` quanto à qualificação de
modelos: 0/6 modelos reais passaram na B6 e o experimento B7 também rejeitou os
candidatos. Nenhum artefato foi promovido e nenhuma operação de produção foi
realizada.

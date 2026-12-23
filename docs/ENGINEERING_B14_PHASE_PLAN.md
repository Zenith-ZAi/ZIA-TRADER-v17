# B14 — preflight, replay real e execução virtual integrada

**Data UTC:** 2026-12-17. **Escopo:** completar a integração de engenharia B14, sem ativar Mainnet, autonomia ou produção.

## Baseline auditado

A B13 preserva broker virtual determinístico, ledger por conta/fill, atualização incremental de fills parciais, proteções condicionais, cancelamento reconciliado e bloqueio de short spot. O log `docs/evidence/b13_execution_focused.log` registra **13 testes focados aprovados**. Não existe relatório final B13 nesta cópia de trabalho; a B14 usa esse log e o resumo autorizado no prompt como baseline, sem reabrir os testes ou reescrever os módulos.

O inventário registra **348 arquivos Python, 62 rotas e 12 Gates**. `docs/evidence/b14/baseline_audit.json` conserva caminhos, hashes, contratos frontend, metadados de modelos, datasets e manifesto. Backend: FastAPI/SQLAlchemy. Frontend: `web/index.html`, `web/app.js`, `web/styles.css`, já dentro do repositório, porém apenas conectado por polling e chamadas HTTP.

O Ensemble ativo possui três classes, mas permanece sintético. Transformer e LSTM têm saída escalar de retorno, não três probabilidades. Os candidatos B12 usam Ensemble real calibrado e continuam `production_eligible=false`. O preflight deve recusar inferência incompatível, sem promover nenhum artefato.

## Sequência incremental

| Subfase | Entrega |
|---|---|
| B14.0 | Auditoria inicial e separação das evidências |
| B14.1 | Preflight determinístico de artefatos, features, saídas e calibração |
| B14.2 | Replay real pequeno com validação UTC/ordem/duplicidade, features causais, regime e volatilidade |
| B14.3 | Ciclo virtual com ordens explícitas, fees, slippage e P&L; replay não é transação |
| B14.4 | Matriz G1–G12 com enforcement no OrderManager e fail-closed |
| B14.5 | Status autoritativo por API, painel de gates/modelos/broker/ledger, cancelamento e WS com reconexão |
| B14.6 | Testes A–J focados e regressão com serviços reais |
| B14.7 | Relatório final, evidências, arquivos, dependências, blockers e prontidão VPS |

## Diretrizes

Preservar a implementação B13. Usar fixtures determinísticas e janela histórica pequena; APIs de mercado podem alimentar validação, mas nenhuma ordem real é enviada. Não executar treino pesado, soak, stress, load, deploy ou provisionamento VPS. Credenciais permanecem fora do Git. Frontend exibe somente respostas autoritativas do backend e nunca armazena tokens persistentemente.

## Status de engenharia e produção

`COMPLETED` só é usado para entrega validada neste recorte. `VERIFIED_IN_SANDBOX` descreve o ambiente. `PENDING_VPS_QUALIFICATION` descreve testes operacionais futuros. `PRODUCTION_BLOCKED` permanece obrigatório: nenhum modelo está qualificado para produção e a autorização live continua fechada.

## Entregáveis B14

Relatório de auditoria, preflight JSON, replay real separado do ciclo virtual, evidência de gates e frontend/backend, testes A–J, regressão, arquivos/dependências, blockers e `docs/ENGINEERING_B14_IMPLEMENTATION_REPORT.md`.

## Progresso operacional — 2026-12-17 UTC

Implementados `ai/preflight.py`, `core/historical_replay.py`, API `/system/status`, `/models/preflight`, `/order/cancel`, WS snapshot autenticado por primeira mensagem efêmera (navegadores não podem definir header Authorization), frontend `state.js` com validação G1–G12/reconexão e monitor de broker/ledger. `/status` corrigido para ler ledger runtime B13 (era legado). Evidência real corrigida: candidatos BTC/ETH READY_FOR_SANDBOX_INFERENCE, neurais PENDING_VPS_TRAINING, ensemble ativo PENDING_VPS_TRAINING; produção false. Replay API120 barras,119 fechadas/119 features válidas,2 intervalos irregulares => PARTIAL. Binance120 fechadas,87 features válidas após warmup do prefixo completo,zero gaps. 58 testes existentes passaram;1 falha transitória de fake runtime corrigida. Testes B14/E2E e regressão completa ainda pendentes.

B14 testes focados: 15/19 aprovados na rodada prévia; correções reais de canonical_symbol do broker virtual, schema completo de Gates no snapshot, tags de execução virtual e sincronização de caixa. Teste JS usa node/vm, reconexão limitada a16s+jitter. Falhas restantes são expectativas de fixtures/reaproveitamento G11 e fechamento de WS em teste, ainda em ajuste. Testnet/treinamento pesado não executados; evidência real API já salva no repositório.

## Fechamento final — 2026-12-18 UTC

O progresso anterior desta seção é histórico e foi substituído pelas evidências finais. O replay API usa **120 fechados/120 features válidas => PARTIAL**; Binance **120 fechados/87 features válidas após warmup => PASSED**. B14 focados: **19 passed, 0 skipped**. Focados consolidados B13/B7/B8/B6/B9/B14: **95 passed**. Regressão local final: **813 passed, 0 failed, 0 skipped, 4 deselected**. Os quatro opt-in externos Binance Testnet estão bloqueados por HTTP451 restricted_location/InvalidStatus; nenhuma credencial foi declarada aprovada nesta sessão. Lifecycle virtual, matriz12/12 e contrato API/frontend PASSED. Produção BLOCKED, 0 modelos reais promovidos. Não houve commit/push/deploy/Mainnet/ordem financeira real/treino pesado/VPS provisionada. Relatório final: `docs/ENGINEERING_B14_IMPLEMENTATION_REPORT.md`; estado: `docs/evidence/b14/regression/final_status.json`.

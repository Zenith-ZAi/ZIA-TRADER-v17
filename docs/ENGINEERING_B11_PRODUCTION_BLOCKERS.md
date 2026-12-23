# ENGINEERING B11 — PRODUCTION BLOCKERS

Data: 2026-12-14 (UTC) · Sandbox Manus · HEAD `649a763` · Sem deploy/live/Mainnet.

## 1. Veredito

A B11 fechou lacunas de integração e exercitou KMS AWS e Binance Spot Testnet
reais. Ainda assim, **produção financeira permanece BLOCKED**. O bloqueio não é
um defeito de código reproduzível; é a ausência de pré-requisitos operacionais
e de um modelo real qualificado.

## 2. Blockers abertos

| ID | Blocker | Pré-requisito exato | Impacto | Estado |
| --- | --- | --- | --- | --- |
| B11-PROD-1 | 0/6 modelos reais `production_eligible` | Treino/walk-forward com edge OOS, métricas aprovadas e artefatos reais registrados; não relaxar gates | G4 bloqueia toda entrada autônoma | **ABERTO** |
| B11-PROD-2 | VPS não provisionada | Host, DNS, TLS, firewall, PostgreSQL/Redis persistentes, secrets manager e preflight real | Sem latência/throughput/soak em host real | **ABERTO** |
| B11-PROD-3 | Sem soak/latência/throughput | Execução contínua em VPS por janela acordada, com métricas e critérios de aceite | Não há prova de operação prolongada | **ABERTO** |
| B11-PROD-4 | Sem backup/restore no VPS | `pg_dump`/`pg_restore`, restore testado, RPO/RTO documentados | Risco de perda de ledger/estado | **ABERTO** |
| B11-PROD-5 | Sem browser E2E | Playwright/Selenium + ambiente; fluxo login → dashboard → ordem manual | `/ui` validado apenas por API/assets | **ABERTO** |
| B11-PROD-6 | Sem autorização explícita para Mainnet/live | Aprovação humana registrada, armadura live, limites e kill switch revisados | Mainnet proibida | **ABERTO** |
| B11-PROD-7 | Multi-tenant não implementado | Provisionamento por tenant, backfill, risco/ledger por tenant e revisão de arquitetura | Produto é single-tenant explícito | **FORA DO ESCOPO** |
| B11-PROD-8 | Credenciais KMS/Testnet fora do cofre do projeto | Migrar para cofre KMS com rotação/CloudTrail | Credenciais em arquivos 600, não versionadas | **PARCIAL** |

## 3. Blockers fechados ou reduzidos na B11

| Item | Resultado |
| --- | --- |
| KMS AWS real | STS/DescribeKey OK; key `enabled=true`, `ENCRYPT_DECRYPT`; 31 testes reais incluem KMS |
| Binance Spot Testnet real | Compra/venda/proteção/limite/cancelamento/rejeição/reconciliação PASSED |
| G2 timestamp em produção/staging | Corrigido e testado |
| Proteções órfãs | Corrigidas: cancelamento pós-saída e evidência 2/2 |
| Reconciliação de proteções | Corrigida: proteções ativas reconhecidas; intents normais seguem fail-closed |
| Cancelamento após restart | Corrigido: `openOrders` registra símbolo |
| Precisão de stop/alvo | Corrigida: tick/step/minNotional |
| Duplicidade | Fail-closed na Testnet; engine idempotente coberto por testes |
| Rejeição da exchange | Evidência real `-1013 PERCENT_PRICE_BY_SIDE` |

## 4. O que não bloqueia engenharia

- PnL negativo da amostra Testnet: é resultado econômico, não falha de código.
- `AUTH_MODE=demo`: aceitável no Sandbox; produção exige `env`/`database`.
- `TENANT_MODE=single`: decisão de produto, não bug.
- Ausência de frontend E2E: lacuna de validação, não de lógica de negociação.

## 5. Critérios para remover o bloqueio de produção

1. Pelo menos um conjunto Transformer/LSTM/Ensemble real com métricas OOS
   aprovadas e `production_eligible=true`, registrado e versionado.
2. VPS provisionada com TLS, firewall, PostgreSQL/Redis persistentes e
   credenciais no cofre KMS.
3. Preflight, startup, worker e reconciliação `ok` na VPS.
4. Soak/latência/throughput dentro dos limites acordados.
5. Backup/restore ensaiado com RPO/RTO.
6. Browser E2E do fluxo manual aprovado.
7. Autorização humana explícita para live/Mainnet, com armadura e limites
   revisados.

Até lá, `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`,
`LIVE_KILL_SWITCH=true`, `AUTONOMOUS_TRADING_ENABLED=false`,
`NEURAL_MODELS_ENABLED=false` e `AUTO_START_ENGINES=false` permanecem os
defaults seguros.

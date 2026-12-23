# ENGINEERING_BLOCKERS

Registro de bloqueios reais, com o pré-requisito exato que falta. Atualizado
2026-12-14 (B12 concluída em pesquisa; qualificação de modelo e VPS pendentes).

## Resolvidos

| Bloqueio | Resolução |
| --- | --- |
| Sem PostgreSQL no Sandbox (4 testes `SKIPPED`) | Instalado PostgreSQL 16.15, `zia_test` criado, `TEST_DATABASE_URL` ativo; suíte roda 440 testes com 0 skips |
| `pip install -r requirements.lock` falhava (`torch+cpu`) | Uso de `uv pip sync --torch-backend cpu`, igual ao CI |
| Estado de execução perdido entre sessões | `.engineering/state/` + `ENGINEERING_PHASE_TRACKER.md` versionados |
| Sem Redis no Sandbox (B4) | Instalado Redis 7.0.15; `scripts/sandbox/redis_local.sh` sobe instância em loopback; 11 testes de serviço real (`ZIA_REDIS_TEST_URL`, SKIPPED sem serviço) e correção do TOCTOU em `renew_lock`/`release_lock` via `EVAL` CAS |
| Sem dataset OHLCV autorizado (B1) | Ingerido o arquivo público da Binance: BTCUSDT+ETHUSDT, 1h, 2022-01→2025-11, 94 arquivos, 34.319 barras/símbolo, cobertura 0,999971, manifesto com SHA-256; `train_oos` executado nos dados reais (candidato rejeitado pelo gate de calibração) |
| B4-LIVE — execução live por usuário | **RESOLVIDO 2026-12-08**: adapter mainnet aceita credencial do cofre; fábrica exige gate + armadura durável (`live_execution_arm_v1`, migração `b4d2e4f6a8c0`) + `LIVE_RISK_CONFIG_APPROVED` + `risk_guard` opcional. Live segue desligado por padrão; 11 testes PASSED, nenhuma ordem real enviada. |
| B4-WS — user-data stream | **RESOLVIDO 2026-12-08**: REST listenKey removido pela Binance (HTTP 410); implementado `userDataStream.subscribe.signature` na WebSocket API. Assinatura real na Testnet `status=200`, `subscriptionId=0`; 6 testes PASSED. |
| B4-RL — rate limiting distribuído | **RESOLVIDO 2026-12-08**: janela fixa atômica no Redis por IP/usuário, chave SHA-256, fallback local auditável e `X-Forwarded-For` só com proxy confiável; 7 testes PASSED (6 com Redis real) + 11 do `RedisCache`. |
| B4-KMS / B4-EXCH — KMS AWS e Binance Testnet reais | **RESOLVIDO 2026-12-06**: credenciais herdadas (`KMS-IAM-KEYS.txt`, `Sandbox-Testnet-v3.txt`), STS/DescribeKey/`/account` OK; `b4_real_evidence.py` → 7 passed; defeito do store SQL do cofre corrigido e coberto por regressão. Ver `docs/ENGINEERING_B4_REAL_INTEGRATIONS.md` |

## Abertos

| ID | Bloqueio | Tipo | Pré-requisito exato | Impacto |
| --- | --- | --- | --- | --- |
| B2 | Homologação de exchange | **Fechado na Spot Testnet** (2026-11-30T04:43Z); resta migrar a credencial do `.env` para o cofre (B3) | Provedor de cofre ativo (AWS KMS) e `EXCHANGE_CREDENTIAL_SOURCE` sem override de ambiente | Tentativa 3: `time()` ok, saldos presentes, compra `19193747` e venda `19193751` `FILLED` (0,001 BTC), saldo final `9999.99999 USDT`, posição zerada; sonda de credencial 10/10 PASS. Demo Trading segue 451 por região (não bloqueia). Ver `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md` |
| B3 | KMS para credenciais | **FECHADO** (2026-12-03) — auditoria `PASSED` e 2 testes de integração real verdes | Migrar a credencial de exchange para o cofre (`EXCHANGE_CREDENTIAL_SOURCE=vault`) e planejar rotação/CloudTrail | `DescribeKey` ok; encrypt 187 bytes, roundtrip ok, contexto errado rejeitado, store durável v1/v2 sem plaintext; `NotFoundException` era região (`AWS_REGION=us-east-1` × CMK `us-east-2`) — `AwsKmsClient` agora deriva a região do ARN. Ver `docs/ENGINEERING_B3_KMS_CLOSURE.md` |
| B5 | Docker ausente no Sandbox | **RESOLVIDO 2026-12-09** | — | `docker.io` + compose instalados, daemon ativo, imagem `zia-trader:b5-audit` construída; containers exigem `--network host` (iptables raw ausente) |
| B6 | Nenhum modelo real qualificado | **ABERTO — PARTIALLY_COMPLETED** | Features/arquitetura com edge OOS + treino em VPS/GPU + walk-forward; não relaxar gates | B1 certificado e três pipelines executados; 0/6 modelos passaram (acurácia OOS < 0,52 e retorno negativo); nenhum artefato promovido; runtime sintético; ver `docs/ENGINEERING_B6_IMPLEMENTATION_REPORT.md` e `docs/ENGINEERING_B6_BLOCKERS.md` |
| B5-rollback | `mark_rollback` sem advisory lock | Resolvido (defesa em profundidade) | — | Lock adicionado com a mesma ordem de aquisição de `activate` (linha → advisory). **Não há defeito reproduzível**: o teste de concorrência passa com e sem a mudança, porque os row locks já serializam. Registrado como simetria defensiva, não como correção de bug |
| B8-multi | **Multi-tenant** (isolamento por tenant) | Arquitetura | Provisionamento de tenant, backfill de dados legados, contrato de risco/ledger por tenant, revisão humana | Decisão de 2026-11-29: produto é **single-tenant explícito**; `TENANT_MODE=multi` é recusado em Settings e no startup. Multi-tenant segue não implementado e agora é impossível por construção. Ver `docs/ENGINEERING_DECISION_B8_TENANCY.md` |

| B5-model | Artefatos neurais ativos (Transformer/LSTM/Ensemble) | **RESOLVIDO 2026-12-10 (runtime sintético)** | — | Os três modelos treinados, registry `active` e carregados; cobertura integral exigida (falta força HOLD); artefatos `production_eligible=false`. Edge de mercado segue dependente do dataset B1 |
| B5-perf | Amostra Testnet insuficiente para performance | Evidência | Múltiplos ciclos/regimes com retornos persistidos | n=1; Adaptive Kelly desabilitado; nenhuma alegação de lucratividade |

## Regras mantidas

- Bloqueio não é contornado com fixture, mock de mercado ou relaxamento de gate.
- Teste `SKIPPED` **não** conta como aprovado; por isso B1–B6 permanecem
  explicitamente abertos mesmo com suíte verde.
- Nenhum bloqueio autoriza habilitar live trading, autonomia, ensemble runtime ou
  ordens reais.

## B7 — validação funcional (2026-12-11)

| ID | Item | Tipo | Pré-requisito | Impacto |
| --- | --- | --- | --- | --- |
| B7-FUNC | Frontend/backend/lifecycle B7 no Sandbox | **FECHADO FUNCIONAL** (2026-12-11) | VPS para treino multi-fold e E2E | 25/25 smoke, 3/3 dados, 726 passed/8 skipped/0 failed; Mainnet desligada; nenhum modelo promovido |
| B7-EXT | KMS/Testnet/browser não exercitados na B7 | Credencial/ferramenta | KMS key + Binance Testnet keys + Playwright/Selenium | 4 KMS + 4 Testnet SKIPPED; sem E2E de navegador; não é falha funcional |

## B8–B10 — bloqueios consolidados (2026-12-12)

| ID | Item | Tipo | Pré-requisito | Impacto |
| --- | --- | --- | --- | --- |
| B8-GATES | Gates G1–G12 centralizados | **FECHADO em engenharia** | — | 19 testes B8; entrada/saída/confirmação/pré-envio fail-closed; nenhum bypass de Sniper |
| B9-MODEL | Qualificação OOS antes de `activate` | **FECHADO em engenharia** | — | 16 testes B9; candidato sem validação/teste, retorno positivo ou sem MSE é recusado |
| B10-INT | Integração completa API/worker/Core/ledger/frontend | **FECHADO em engenharia** | — | 216 passed na matriz; preflight 12/12 local; compose válido |
| B10-PROD | Produção financeira | **ABERTO** | Modelo real `production_eligible` + VPS + soak/latência/throughput + backup/restore + autorização live | 0/6 modelos reais; live desligado |
| B10-G2 | G2 aceita preço manual positivo sem timestamp quando não há `data_quality` | **RESOLVIDO B11** | Exigir timestamp em produção/staging e ancorar `quote_observed_at` em leitura real | Corrigido e coberto por 3 testes B11; Sandbox mantém exceção explícita |
| B10-TENANT | Multi-tenant | Arquitetura | Provisionamento por tenant + backfill + risco/ledger por tenant | `TENANT_MODE=multi` recusado; single-tenant explícito |
| B10-EXT | KMS/Binance Testnet reais na B10 | **RESOLVIDO B11** | `ZIA_AWS_KMS_KEY_ID`, AWS keys, `BINANCE_TESTNET_KEY/SECRET` | 31 testes reais PASSED; Testnet B11 PASSED; nenhum Mainnet |
| B10-OPS | VPS não provisionada | Operação | Host, DNS, TLS, firewall, preflight real | Sem latência/throughput/soak/backup-restore em host real |
| B10-E2E | Sem browser E2E | Ferramenta | Playwright/Selenium + ambiente | `/ui` validado por assets/API, não por navegador real |

Nenhum bloqueio foi contornado com fixture, mock de mercado ou relaxamento de
gate. Os oito skips não contam como aprovados. A promoção de modelo e a
autorização live continuam exigindo aprovação explícita.

## B11 — blockers após qualificação autônoma (2026-12-14)

| ID | Item | Tipo | Pré-requisito | Impacto |
| --- | --- | --- | --- | --- |
| B11-REAL | Caminho manual completo na Testnet | **FECHADO em engenharia/Testnet** | — | Compra `4262955`, venda `4263040`, proteções `4262962/4262963` canceladas, limite `4263067` cancelado, reconciliação `ok` |
| B11-G2 | Timestamp de cotação em produção/staging | **FECHADO** | — | G2 recusa `quote_timestamp_missing`; OrderManager ancora timestamp real |
| B11-OCO | Stop/alvo com precisão da exchange | **FECHADO** | — | tickSize/stepSize/minNotional aplicados; evidência Testnet sem `-1111` |
| B11-ORPHAN | Proteções órfãs após saída | **FECHADO** | — | `protection_cancel`; 2/2 canceladas; reconciliação sem ordens abertas |
| B11-REC | Proteções tratadas como não rastreadas | **FECHADO** | — | proteções ativas reconhecidas; intents normais continuam fail-closed |
| B11-RESTART | Cancelamento após restart/`openOrders` | **FECHADO** | — | adapter registra `orderId → symbol` |
| B11-MODEL | 0/6 modelos reais `production_eligible` | **ABERTO** | Treino/walk-forward com edge OOS e métricas aprovadas; não relaxar gates | G4 bloqueia autonomia; 11 cenários IA com 0 autorizações |
| B11-VPS | VPS, soak, latência, throughput, backup/restore | **ABERTO** | Host/DNS/TLS/firewall, PostgreSQL/Redis persistentes, janela de soak, restore testado | Sem prova operacional de produção |
| B11-E2E | Browser E2E | **ABERTO** | Playwright/Selenium + ambiente | `/ui` sem validação por navegador real |
| B11-LIVE | Autorização live/Mainnet | **ABERTO** | Aprovação humana explícita + armadura + limites revisados | Live/Mainnet proibidos |

Os blockers B11-MODEL, B11-VPS, B11-E2E e B11-LIVE são de produção, não de
engenharia. Nenhum foi contornado com fixture ou relaxamento de gate.

## B12 — blockers após calibração em dados reais (2026-12-14)

| ID | Item | Tipo | Pré-requisito | Impacto |
| --- | --- | --- | --- | --- |
| B12-MODEL | Ensemble real calibrado não qualificado | **ABERTO** | Brier skill e retorno líquido consistentes em validação/teste/walk-forward; revisão humana | Isotonic melhorou Brier/ECE, mas Sharpe ficou negativo; F1 caiu; nenhum modelo promovido |
| B12-NEURAL | Transformer/LSTM sem alvo probabilístico de 3 classes | **ABERTO** | Retreino neural com classificação sell/hold/buy e calibração OOS | Modelos ativos continuam sintéticos e `production_eligible=false`; não há probabilidades neurais calibradas |
| B12-VPS | VPS shadow/paper não provisionada | **ABERTO** | Host, DNS/TLS, PostgreSQL/Redis persistentes, cópia dos artefatos, soak/load/backup | Sem latência/throughput/restore reais; produção bloqueada |
| B12-ARTIFACT | RF joblib de ~195 MB por símbolo | **ABERTO** | Object storage ou reexportação comprimida com novo hash | Não versionar no Git; risco de cópia lenta/partida |
| B12-ISOTONIC | Isotonic pode superajustar validação | **MITIGADO PARCIAL** | Walk-forward multi-fold e monitoramento de ECE/Brier | Validação tem 6.854 linhas, mas um único teste 2025 não basta |
| B12-TEST | Teste único concentrado em 2025 | **ABERTO** | Walk-forward por regimes e janelas independentes | Sharpe positivo com 1–2 trades é artefato de amostra |
| B12-E2E | Browser E2E | **ABERTO** | Playwright/Selenium + ambiente | `/ui` ainda sem validação por navegador real |
| B12-LIVE | Live/Mainnet | **ABERTO** | Autorização humana explícita + armadura + qualificação operacional | Proibido nesta fase |

Regra mantida: calibração de probabilidade não é edge econômico. O candidato
B12 permanece `production_eligible=false`; G4 continua bloqueando autonomia.

## B13 — baseline preservado (2026-12-17)

| ID | Item | Tipo | Resultado |
| --- | --- | --- | --- |
| B13-BROKER | Broker/ledger/lifecycle virtual | **FECHADO em engenharia** | 13 testes focados aprovados; preservados sem reescrita |

## B14 — blockers finais (2026-12-18)

| ID | Item | Tipo | Pré-requisito | Impacto |
| --- | --- | --- | --- | --- |
| B14-ENG | Preflight/replay/execução/Gates/API | **FECHADO no recorte local** | VPS/browser/reconciliação remota | 19 focados B14, 813 locais aprovados; produção bloqueada |
| B14-TESTNET | Restrição externa Binance Testnet | **ABERTO — BLOCKED_EXTERNAL_REGION** | Execução em região autorizada, sem proxy/Mainnet | 4 opt-in testes excluídos da regressão local; HTTP451 e InvalidStatus preservados |
| B14-NEURAL | Modelos neurais sintéticos | **ABERTO** | Treino real de três classes e qualificação OOS | Nenhum artefato real promovido |
| B14-VPS | Shadow/paper, TLS, soak, backup | **ABERTO** | VPS, certificados, persistência, janela de teste | Sem qualificação operacional de produção |
| B14-E2E | Browser E2E | **ABERTO** | Navegador/ambiente | Testes API/JS não substituem interação real |
| B14-LIVE | Live/Mainnet | **ABERTO** | Aprovação humana e qualificação operacional | Proibido nesta fase |

As quatro exclusões externas são nomeadas em `docs/evidence/b14/regression/full_local_suite_final.log`. A falha de contrato legado foi corrigida; as demais falhas Testnet não foram ignoradas, convertidas em sucesso condicional ou atribuídas ao código B14.

## B15 — blockers finais (2026-12-21)

| ID | Item | Tipo | Pré-requisito | Impacto |
| --- | --- | --- | --- | --- |
| B15-PREFLIGHT | Credenciais e APIs Sandbox | **FECHADO no recorte local** | VPS/soak/browser | 7 referências disponíveis; 10 checks aprovados; sem segredos expostos |
| B15-TESTNET | Disponibilidade Testnet intermitente | **ABERTO — BLOCKED_EXTERNAL_REGION_INTERMITTENT** | Estabilidade em região autorizada; reexecução controlada | HTTP200 no preflight e HTTP451 em dois opt-in posteriores; 2 testes excluídos da suíte local, falhas preservadas |
| B15-SENTIMENT | Sentimento qualificado e News Shock | **ABERTO** | Provedor autorizado + avaliação de qualidade | 100 headlines públicos comprovam disponibilidade, não qualidade/economia de sentimento |
| B15-ORDERS | Ordem/fill Testnet controlado | **ABERTO** | Estabilidade Testnet + limites revisados + autorização | Somente GET foi testado; nenhuma ordem/fill remoto |
| B15-VPS | VPS/shadow/TLS/soak/backup | **ABERTO** | Provisionamento autorizado em fase futura | Sem qualificação operacional de produção |
| B15-MODEL | Modelos reais OOS | **ABERTO** | Treino real + validação independente | Nenhum modelo promovido |
| B15-E2E | Browser E2E | **ABERTO** | Navegador/ambiente | API e JS não substituem browser real |
| B15-LIVE | Live/Mainnet | **ABERTO** | Aprovação humana e armadura operacional | Proibido nesta fase |

A B15 não gera chaves automaticamente nem usa bypass geográfico. Arquivo de referências fora do repositório, com permissão `0600`. Rotação é recomendada se os anexos forem expostos fora deste ambiente, mas não foi feita automaticamente.

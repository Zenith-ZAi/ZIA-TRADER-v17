# ENGINEERING_B6_IMPLEMENTATION_REPORT

Data: 2026-12-10 (UTC) · Sandbox Manus · Branch `master` · HEAD `649a763`
(sem commit/push/deploy). Escopo: treino e validação Transformer, LSTM e
Ensemble supervisionado com dados de mercado B1 verificáveis, preservando os
invariantes B1–B5.

## 1. Veredito

**`PARTIALLY_COMPLETED`** — a engenharia B6 está implementada, integrada e
testada; os três pipelines executaram em BTCUSDT e ETHUSDT com dataset real
certificado, mas **nenhum dos seis modelos passou nos gates** de qualificação.
Não houve promoção, ativação ou alteração dos artefatos de runtime. O bloqueio
remanescente é de **edge/qualificação de modelo**, não de código, dados ou
infraestrutura do Sandbox. O próximo passo é B7 no VPS.

Motivos objetivos:

- Transformer BTC/ETH: acurácia OOS abaixo de 0,52 e retorno líquido negativo.
- LSTM BTC/ETH: acurácia OOS abaixo de 0,52 e retorno líquido negativo.
- Ensemble BTC/ETH: acurácia OOS ~0,44–0,48 e retorno negativo; além disso,
  memorização severa no treino (~99%).
- Nenhum candidato preencheu simultaneamente acurácia, retorno, MSE e
  proveniência/scaler versionados em validação e teste.

## 2. O que já estava consolidado (B5)

A B5 permanece intacta: 714 testes antes da B6; Testnet 12/12; ledger/migração
`b5a1c3e5f7d9`; HOLD auditável; risco periódico fail-closed; resiliência;
posições sobrevivem a restart; pesos 0,30/0,30/0,40; runtime exige cobertura
integral dos três modelos. A B6 não substituiu arquitetura nem relaxou gates.

## 3. Implementações B6

| Arquivo | Tipo | Função |
| --- | --- | --- |
| `learning/dataset_provenance.py` | novo | Carrega e certifica o B1: provider/dataset/URL, autenticação, símbolo, timeframe, timezone, manifesto, hash canônico, linhas, gaps, cobertura, primeira/última barra, duplicatas, ordem, OHLCV e candles fechados. |
| `learning/neural_training.py` | alterado | Purge/embargo de `horizon` nas duas fronteiras; métricas train/val/test; overfitting; `scaler_version`/`scaler_sha256`; distribuição do alvo; proveniência; `production_eligible` só com dataset real e gates; `all_promoted`. |
| `learning/ensemble_training.py` | alterado | Split com purge; avaliação vetorizada por `predict_proba`; métricas train/val/test; proveniência; `production_eligible`; `promotion_scope`; `dataset_manifest_sha256`; gate de overfitting OOS e diagnóstico separado de memorização. |
| `learning/b6_pipeline.py` | novo | `B6TrainingConfig`, `run_b6_training` em staging e `promote_b6_candidate` com cópia, registro/ativação dos três modelos, verificação de hash, backup/restauração e rollback de registry. |
| `scripts/homologation/b6_real_market_training.py` | novo | Harness real BTCUSDT/ETHUSDT, staging SQLite `data/b6_staging.db`, candidatos em `models/b6_candidates/`; só promove com `--promote` e todos aprovados. |
| `core/engine.py` | alterado | Rejeita artefato `production_eligible=true` sem proveniência real, `dataset_manifest_sha256`, `scaler_version` e `scaler_sha256`. |
| `ai/ensemble_model.py` | alterado | Rejeita Ensemble de produção sem proveniência real certificada. |
| `tests/test_b6_neural_training.py` | alterado | 7 testes de treino, registry, scaler, runtime, HOLD e rejeição. |
| `tests/test_b6_real_data_pipeline.py` | novo | 10 testes de proveniência, tamper, fonte sintética, ordem, purge, overfitting, promoção atômica/rollback. |
| `docs/ENGINEERING_B6_INITIAL_AUDIT.md` | novo | Auditoria e matriz antes de qualquer código. |
| `docs/ENGINEERING_B6_DATA_QUALITY_REPORT.md` | novo | Certificação B1 e reidratação. |
| `docs/evidence/b6_data_quality.json` | novo | Evidência PASSED de hashes/linhas/gaps. |
| `docs/evidence/b6_real_market_training.json` | novo | Métricas reais da execução completa. |
| `docs/ENGINEERING_B6_MODEL_VALIDATION_REPORT.md` | novo | Métricas, gates e leitura correta. |
| `docs/ENGINEERING_B6_TEST_EVIDENCE.md` | novo | Matriz de testes e comando da suíte. |
| `docs/ENGINEERING_B6_BLOCKERS.md` | novo | Bloqueios e pré-requisitos B7. |

O manifesto B1 foi regravado na reidratação com novo `generated_at` e
`elapsed_seconds`; os hashes de ZIP, os hashes de dados e os dois
`dataset_sha256` canônicos permanecem idênticos ao manifesto original.

## 4. Pipeline de treino

1. `load_b1_dataset` valida o arquivo consolidado contra o manifesto. Qualquer
   divergência de hash, linhas, gaps, cobertura, timezone, ordem ou OHLCV
   levanta `DatasetProvenanceError`; não há fallback sintético.
2. Features causais (`ohlcv_features_v2`) e alvo de retorno futuro em 3 barras.
3. Split cronológico 60/20/20. O purge/embargo remove `horizon` amostras em cada
   fronteira: `treino.stop + horizon == validação.start` e
   `validação.stop + horizon == teste.start`.
4. Scaler de features e alvo ajustado apenas no treino; versão/hash persistidos.
5. Treino Transformer e LSTM com seed fixa, threads=1 e determinismo; Ensemble
   Random Forest + XGBoost com as mesmas features/labels.
6. Métricas train/val/test, overfitting e distribuição de classes.
7. Gate explícito; artefato só é copiado do staging se aprovado. O registry
   registra até candidatos rejeitados para auditoria, sem ativá-los.
8. Promoção é uma segunda operação: verifica `status=PASSED`, `all_passed=true`,
   três arquivos, `production_eligible=true`, versões/hashes e registry ativo;
   faz backup dos arquivos anteriores e restaura em qualquer falha.

## 5. Resultado real resumido

Execução: BTCUSDT+ETHUSDT, 8 épocas, seed 42, 34.254 sequências por símbolo;
20.549 treino / 6.848 validação / 6.851 teste. Custo 15 bps.

| Modelo | BTC val. dir. | BTC teste dir. | BTC retorno teste | ETH val. dir. | ETH teste dir. | ETH retorno teste | Status |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Transformer | 0,5171 | 0,5107 | −7,0257 | 0,5012 | 0,4998 | −8,2695 | REJECTED |
| LSTM | 0,5042 | 0,4919 | −5,3013 | 0,5098 | 0,4818 | −11,3789 | REJECTED |
| Ensemble | 0,4159 | 0,4002 | −9,4439 | 0,4315 | 0,4554 | −10,2340 | REJECTED |

O detalhamento completo (MSE, retorno de validação, overfitting, versões e
hashes) está em `docs/ENGINEERING_B6_MODEL_VALIDATION_REPORT.md`.

## 6. Integração com o runtime

- `core/engine.py` continua carregando Transformer/LSTM com scaler do manifesto,
  verificando hash e registry ativo; o Ensemble continua com
  `ensemble_ready=true` quando válido.
- Se qualquer um dos três faltar ou for inválido, o agregador retorna HOLD por
  cobertura insuficiente; o peso ausente não é redistribuído.
- BUY/SELL/HOLD, Decision Snapshot, auditoria, RiskManager e OrderManager não
  foram alterados.
- `production_eligible=true` agora é fail-closed: exige proveniência real
  certificada, manifesto, scaler versionado e hash; um manifesto sintético ou
  incompleto é recusado na carga.
- O runtime ativo continua com os três artefatos sintéticos da B5, todos
  `production_eligible=false`; nenhuma versão B6 foi ativada.
- `b5_neural_runtime_check.py` com `NEURAL_MODELS_ENABLED=true` retornou
  `PASSED`: `neural_ready=true`, `ensemble_ready=true`, pesos 0,30/0,30/0,40
  (`docs/evidence/b6_runtime_check.json`).

## 7. Infraestrutura e ambiente

| Item | Resultado |
| --- | --- |
| PostgreSQL 16 | `127.0.0.1:5432 - accepting connections` |
| Redis 7 | `PONG` |
| Migrações | Head B5 `b5a1c3e5f7d9`; nenhuma migração nova B6 |
| Armazenamento | `models/`, `data/`, `docs/evidence/` com permissão de leitura/escrita do usuário `ubuntu` |
| CPU/RAM | 23 GiB; treino CPU single-thread; sem OOM |
| GPU | Ausente; não foi usada nem alegada |
| KMS | Não exercitado pela B6; B4 tem evidência real separada; B6 não usa credenciais de exchange |
| Testnet/Mainnet | Nenhuma ordem enviada na B6; `mainnet_used=false` por ausência de chamada de ordem |
| Flags | live=false, kill=true, shadow=true, neural=false |

## 8. Testes

Suíte completa: **725 passed, 0 failed, 0 skipped, 0 errors** em 135,73 s.
Testes focados B6: **17 passed**. A matriz completa está em
`docs/ENGINEERING_B6_TEST_EVIDENCE.md`. Os testes cobrem dataset/tamper,
leakage/purge, overfitting, scaler, registry, carga, HOLD, restart, segurança e
invariantes B5.

A execução real foi repetida após a correção do diagnóstico do Ensemble:
Transformer/LSTM tiveram hashes de artefato, versões de scaler e métricas de
validação/teste idênticos nas duas execuções, nos dois símbolos
(`docs/evidence/b6_reproducibility.json`). O hash do Ensemble mudou apenas pelo
metadata diagnóstico adicional; as métricas ficaram idênticas.

## 9. Arquivos de evidência

- `docs/evidence/b6_data_quality.json`: 94 ZIPs, 94 hashes de dados, 2 hashes
  canônicos, 68.638 barras, 2 gaps compartilhados.
- `docs/evidence/b6_real_market_training.json`: execução completa, métricas,
  proveniência, versões e hashes.
- `docs/evidence/b6_reproducibility.json`: comparação das duas execuções reais.
- `docs/evidence/b6_runtime_check.json`: carga dos três modelos sintéticos no
  runtime, sem promoção B6.
- `docs/ENGINEERING_B6_DATA_QUALITY_REPORT.md`: certificação e comando de
  reidratação.
- `docs/ENGINEERING_B6_MODEL_VALIDATION_REPORT.md`: leitura dos gates.
- `docs/ENGINEERING_B6_TEST_EVIDENCE.md`: testes e cobertura.
- `docs/ENGINEERING_B6_BLOCKERS.md`: bloqueios e B7.

## 10. Riscos e limites

- Sem edge demonstrado; não promover os candidatos atuais.
- O Ensemble memoriza o treino; o diagnóstico separa isso do gap OOS, mas o
  modelo continua reprovado por acurácia/retorno.
- O dataset tem um gap real em `2023-03-24T13:00Z`; não foi interpolado.
- Apenas dois símbolos e um timeframe; não há prova de generalização para outros
  regimes.
- O treino é CPU e relativamente lento; o VPS deve usar GPU/CPU dedicada.
- Nenhum soak de 24–72 h, nenhum teste live, nenhum deploy.

## 11. Próximos passos B7 (VPS)

1. Provisionar VPS com GPU/CPU dedicada, feed Testnet, KMS e monitoramento.
2. Ampliar símbolos/timeframes/regimes e fazer walk-forward com múltiplos folds.
3. Testar features, arquiteturas e calibração de probabilidade sem data snooping.
4. Manter os gates atuais até um protocolo pré-registrado justificar mudança.
5. Só promover artefato `production_eligible=true` após todos os gates e
   validação de restart; manter live desligado até aprovação explícita.
6. Executar soak de 24–72 h e comparar Testnet com backtest antes de qualquer
   discussão de Mainnet.

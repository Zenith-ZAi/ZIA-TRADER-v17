# ENGINEERING_B6_BLOCKERS

Data: 2026-12-10 (UTC) · Sandbox Manus · sem commit/push/deploy.
Estados usados: `OPEN`, `MITIGATED`, `CLOSED`, `OUT_OF_SCOPE_FOR_SANDBOX`.

## 1. Resumo

A B6 **executou** os três pipelines com dados reais certificados, mas **nenhum
modelo passou nos gates** de acurácia direcional e retorno líquido positivo em
validação e teste. O runtime permanece com os artefatos sintéticos da B5. O
bloqueio é de **qualificação de modelo/edge**, não de implementação, dados ou
infraestrutura do Sandbox.

## 2. Bloqueios abertos

| ID | Bloqueio | Tipo | Pré-requisito exato | Impacto/estado |
| --- | --- | --- | --- | --- |
| B6-MODEL | Nenhum Transformer/LSTM/Ensemble real atinge o gate | Modelo/edge | Features e/ou arquitetura com poder preditivo OOS; treino em VPS com mais épocas/GPU; validação walk-forward | **OPEN**. Todos os seis modelos (3 × 2 símbolos) foram rejeitados; nenhum artefato real foi promovido. Não relaxar `min_directional_accuracy=0.52` nem retorno > 0 após 15 bps sem justificativa documentada. |
| B6-PROD | Não há artefato `production_eligible=true` | Qualificação | Um modelo real precisa passar por todos os gates e pela promoção atômica | **OPEN**. `NEURAL_MODELS_ENABLED=false`; artefatos ativos são sintéticos e `production_eligible=false`. |
| B6-VPS | Treino de produção e modo ao vivo não pertencem ao Sandbox | Ambiente | VPS com GPU/CPU dedicada, feed contínuo, KMS e Testnet; soak e monitoramento | **OUT_OF_SCOPE_FOR_SANDBOX**. Próxima fase B7; não declarar live validado aqui. |
| B6-GPU | Treino real em CPU | Capacidade | GPU no VPS ou orçamento de CPU maior | **MITIGATED** no Sandbox: 2 símbolos × 8 épocas concluídos; não é bloqueio de engenharia. |
| B6-GAP | Um candle ausente em `2023-03-24T13:00Z` nos dois símbolos | Dados | Manter gap documentado; não interpolar; cobertura 0,999971 > 0,995 | **CLOSED/MONITORADO**. Não foi substituído por sintético. |
| B6-KMS | AWS KMS não exercitado pela B6 | Infraestrutura | Teste real da B4 já documentado; B6 não usa credencial de exchange | **OUT_OF_SCOPE_FOR_B6**. Nenhuma alegação de validação KMS nesta fase. |

## 3. Evidência do bloqueio de modelo

Treino real: BTCUSDT e ETHUSDT, 1h, 2022-01 → 2025-11, 8 épocas, seed 42,
split cronológico 60/20/20 com purge/embargo de 3 barras. Os números completos
estão em `docs/ENGINEERING_B6_MODEL_VALIDATION_REPORT.md` e
`docs/evidence/b6_real_market_training.json`.

Motivos de rejeição:

- Transformer BTC: validação 0,5171 e teste 0,5107 (< 0,52); retorno líquido
  validação −6,0397 e teste −7,0257.
- Transformer ETH: validação 0,5012 e teste 0,4998; retorno −8,2927 / −8,2695.
- LSTM BTC: validação 0,5042 e teste 0,4919; retorno −3,9730 / −5,3013.
- LSTM ETH: validação 0,5098 e teste 0,4818; retorno −6,4946 / −11,3789.
- Ensemble BTC: validação 0,4486 e teste 0,4366; retorno −9,1062 / −9,4439.
- Ensemble ETH: validação 0,4584 e teste 0,4798; retorno −10,3781 / −10,2340.

Nenhum modelo preencheu simultaneamente acurácia ≥ 0,52, retorno líquido > 0 e
MSE melhor que o preditor trivial em validação **e** teste. O Ensemble também
apresentou memorização severa (acurácia de treino ~99% contra ~45% fora da
amostra), registrada como `memorization_warning`, sem confundi-la com o gap
validação-teste.

## 4. O que não é bloqueio

- Dataset B1: disponível, reidratado e certificado; 94/94 hashes de ZIP e 94/94
  hashes de dados conferem.
- PostgreSQL 16: `accepting connections`; migrações B5 no head.
- Redis 7: `PONG`.
- Dependências de treino: PyTorch CPU, scikit-learn, XGBoost e joblib presentes.
- Testes: 725 passed, 0 failed, 0 skipped.
- Runtime: Transformer/LSTM/Ensemble sintéticos continuam carregáveis; HOLD por
  cobertura ausente permanece intacto.
- Nenhuma ordem Mainnet, nenhum segredo exposto, nenhum commit/push/deploy.

## 5. Regras para o B7

1. Não promover candidato reprovado para “fazer o live funcionar”.
2. Não trocar o gate por um threshold mais baixo sem novo protocolo pré-
   registrado e validação walk-forward.
3. Não usar dados sintéticos para certificar edge.
4. Treinar e testar em VPS com GPU/CPU dedicada, feed Testnet e soak; manter
   `LIVE_TRADING_ENABLED=false` e kill switch até aprovação explícita.
5. Registrar proveniência, hashes, scaler, versão e métricas de cada candidato.

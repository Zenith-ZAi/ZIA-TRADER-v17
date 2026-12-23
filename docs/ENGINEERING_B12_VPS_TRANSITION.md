# ENGINEERING_B12_VPS_TRANSITION

**Objetivo:** preparar a passagem dos candidatos calibrados da B12 do Sandbox
para uma VPS de shadow/paper, sem live/Mainnet e sem declarar produção.

## 1. Artefatos gerados

Cada símbolo gera um diretório independente:

```
models/b12_candidates/<run_id>/<SYMBOL>/
├── rf_model.joblib
├── xgb_model.joblib
├── ensemble_metadata.json
├── calibration.json
└── b12_model_card.json
```

O run atual é `20261214T200534198483Z`, com BTCUSDT e ETHUSDT. O
`b12_model_card.json` contém:

- `artifact_sha256` do conjunto RF+XGB+metadata;
- `calibration_sha256` do JSON de calibração;
- `dataset_sha256` e `dataset_manifest_sha256`;
- período, cobertura, gaps e timezone do dataset;
- splits, purge/embargo e `test_used_for_fit=false`;
- métricas de validação/teste e deltas da calibração;
- `qualification.production_eligible=false`;
- `safety.mainnet_used=false`, `orders_submitted=0`, `promotion=none`.

O `calibration.json` é versionado por `schema_version=b12_calibration_v1`,
método (`temperature` ou `isotonic`), parâmetros e metadados de ajuste. Não
contém segredos.

## 2. Tamanho e transporte

O Random Forest é o artefato dominante:

| Símbolo | `rf_model.joblib` | `xgb_model.joblib` | Metadata + calibração |
| --- | ---: | ---: | ---: |
| BTCUSDT | ~195,7 MB | ~1,0 MB | ~54 KB |
| ETHUSDT | ~193,3 MB | ~1,0 MB | ~54 KB |

Consequências:

1. Não commitar `models/b12_candidates/` no Git; o `.gitignore` deve excluir
   artefatos binários grandes.
2. Transportar por S3/object storage ou pacote comprimido com hash; validar
   `artifact_sha256` e `calibration_sha256` após a cópia.
3. Se o runtime exigir imagem menor, reexportar o RF com compressão
   (`joblib.dump(..., compress=3)`) e gerar novo hash/model card; não reutilizar
   o hash antigo.
4. Nunca copiar `~/.aws`, `~/.zia` ou credenciais junto com os modelos.

## 3. Contrato de inferência

O ponto de entrada de pesquisa é:

```python
from ai.calibrated_ensemble import CalibratedEnsembleModel

model = CalibratedEnsembleModel.load(
    "<artifact_dir>",
    "<artifact_dir>/calibration.json",
)
action, confidence = model.predict(features.tail(1))
probabilities = model.predict_proba(features)
```

Requisitos:

- features no schema `ohlcv_features_v2`, com as 10 colunas
  `MODEL_FEATURE_COLUMNS` na mesma ordem;
- `features` não vazio, finito e com índice temporal coerente;
- `EnsembleModel` carregado com `production_eligible=false` permitido, mas
  nunca tratado como aprovado;
- qualquer erro de schema/calibração retorna `hold/0.5`;
- a confiança calibrada é a probabilidade da classe vencedora, não uma
  probabilidade de lucro.

O runtime atual não usa o wrapper. A VPS deve primeiro executá-lo em shadow,
comparando `raw` e `calibrated` sem enviar ordens.

## 4. Contrato de dados para a VPS

A VPS deve reproduzir o pipeline B1:

| Requisito | Valor |
| --- | --- |
| Provider | Binance public archive (`data.binance.vision`) |
| Dataset | Spot monthly klines |
| Timeframe | 1h |
| Timezone | UTC explícito |
| Símbolos B12 | BTCUSDT, ETHUSDT |
| Período B12 | 2022-01 a 2025-11 |
| Cobertura mínima | 0,995 |
| Gaps | Não interpolar; registrar e manter proveniência |
| Hash | SHA-256 canônico do frame + hash do manifesto |
| Features | `ohlcv_features_v2`, 10 features causais |

Dados live só devem ser usados para preparar interfaces e medir latência; não
devem substituir o dataset histórico de treino. Dados sintéticos continuam
restritos a edge cases controlados e não contam como edge de mercado.

## 5. Monitoramento mínimo na VPS

Antes de qualquer sombra com capital, coletar por janela:

- Brier, ECE, NLL e reliability curve contra labels realizados;
- distribuição de confiança bruta e calibrada;
- cobertura de sinais e taxa de HOLD;
- desacordo entre Transformer, LSTM e Ensemble;
- drift de features e de calibração;
- latência p50/p95/p99 da inferência;
- erros de schema, NaNs, timeouts e falhas de carregamento;
- reconciliação de posições/ordens e contagem de ordens abertas;
- logs sem segredos e com `model_version`, `calibration_sha256` e
  `dataset_sha256`.

Alertas sugeridos:

- ECE > 0,10 por 3 janelas consecutivas;
- Brier pior que climatologia por 3 janelas;
- cobertura cair abaixo do mínimo operacional;
- divergência de hash entre artefato e model card;
- qualquer tentativa de inferência com features fora do schema;
- qualquer `production_eligible=true` sem aprovação registrada.

## 6. Runbook de shadow/paper

1. Provisionar host com Python 3.12, dependências do `requirements.lock`,
   PostgreSQL/Redis persistentes e relógio UTC.
2. Copiar o dataset certificado ou montar o storage somente-leitura; validar
   manifesto e hashes.
3. Copiar os candidatos B12 por object storage; validar `artifact_sha256` e
   `calibration_sha256`.
4. Executar `CalibratedEnsembleModel.load` e uma inferência de fumaça em uma
   barra conhecida; comparar com o JSON de evidência do Sandbox.
5. Rodar shadow sem ordens: gerar ação/confiança, votação e relatório de gates,
   mas manter `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`,
   `LIVE_KILL_SWITCH=true`, `AUTONOMOUS_TRADING_ENABLED=false`.
6. Medir latência, throughput, erros, Brier/ECE e drift por janela.
7. Executar soak curto e backup/restore; registrar RPO/RTO observados.
8. Só então abrir revisão humana de promoção.

## 7. Critérios para promoção (não atendidos hoje)

A promoção exige todos os itens:

- modelo treinado em dados reais certificados, com OOS multi-fold e sem
  vazamento;
- Brier skill contra climatologia acima do gate em validação e teste, não apenas
  em um fold;
- retorno líquido positivo após custos/slippage em janelas independentes;
- calibração estável fora da amostra;
- integração G1–G12 fail-closed, com G4 bloqueando até aprovação explícita;
- soak/load/backup/restore na VPS;
- monitoramento de drift e calibração;
- revisão humana e autorização live separada.

Nenhum desses itens autoriza `production_eligible=true` por si só. A decisão
deve ser registrada em um artefato de qualificação independente.

## 8. O que não fazer

- Não copiar os modelos sintéticos ativos para a VPS como se fossem reais.
- Não promover o candidato B12 porque a isotonic melhorou Brier/ECE.
- Não escolher threshold no teste nem usar o melhor Sharpe histórico como
  critério de produção.
- Não habilitar Mainnet, live trading ou autonomia durante o shadow.
- Não versionar joblib de ~195 MB no Git.
- Não declarar `production_eligible=true` sem qualificação operacional.

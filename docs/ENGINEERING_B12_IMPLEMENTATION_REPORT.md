# ENGINEERING_B12_IMPLEMENTATION_REPORT

**Fase:** B12 — AI Core Training, Data Collection and Model Calibration  
**Data:** 2026-12-14  
**Run de calibração:** `20261214T200534198483Z`  
**Status geral:** `COMPLETED_RESEARCH_ONLY`; produção `BLOCKED`.

## 1. O que já estava consolidado antes da B12

A B1–B11 permanece preservada. A B11 concluiu o caminho autônomo em
engenharia/Testnet, com `mainnet_used=false`, compra `4262955`, venda `4263040`,
proteções `4262962/4262963` canceladas, limite `4263067` cancelado, PnL
`-0,0242424 USDT` e reconciliação final `ok`. As correções de G2, OCO,
cancelamento pós-saída, reconciliação de proteções e `openOrders` continuam
válidas. A B11 também registrou 11 cenários de IA, todos fail-closed, e 776
testes completos sem falhas/skips no ambiente com PostgreSQL/Redis/credenciais.

O que faltava era exatamente o objeto da B12: transformar medição de
calibração em um mecanismo reutilizável, testá-lo em dados reais e medir o
efeito na confiança, na votação e nos gates. A B12 não reabriu a arquitetura da
B11 nem promoveu os modelos sintéticos ativos.

## 2. Auditoria B12.0/B12.1

O dataset B1 foi certificado pelo manifesto
`data/manifests/binance_spot_1h_2022-01_2025-11.json`:

| Item | BTCUSDT | ETHUSDT |
| --- | ---: | ---: |
| Barras | 34.319 | 34.319 |
| Início | 2022-01-01T00:00Z | 2022-01-01T00:00Z |
| Fim | 2025-11-30T23:00Z | 2025-11-30T23:00Z |
| Gaps | 1 | 1 |
| Cobertura | 0,999970862 | 0,999970862 |
| Features NaN | 0 | 0 |
| Features infinitas | 0 | 0 |

A distribuição de labels com horizonte 3 e thresholds ±0,1% é:

| Símbolo | Sell | Hold | Buy |
| --- | ---: | ---: | ---: |
| BTCUSDT | 0,4084 | 0,1656 | 0,4260 |
| ETHUSDT | 0,4300 | 0,1233 | 0,4467 |

No horizonte 12, a classe hold cai para 0,0867 no BTC e 0,0583 no ETH. Isso
aumenta o desbalanceamento e explica por que o horizonte 12 do B6 foi frágil;
a B12 manteve horizonte 3 para a calibração principal.

Os artefatos ativos continuam sintéticos:

| Artefato | `production_eligible` | `promotion_scope` |
| --- | --- | --- |
| `models/transformer.pt` | false | `synthetic_pipeline_validation` |
| `models/lstm.pt` | false | `synthetic_pipeline_validation` |
| `models/ensemble_metadata.json` | false | `synthetic_pipeline_validation` |

Os dois candidatos B12 novos foram marcados `production_eligible=false`,
`qualification_status=sandbox_research` e
`promotion_scope=real_market_research_not_production`.

## 3. O que foi implementado

### 3.1 Núcleo de calibração

`learning/calibration.py` implementa:

- `ProbabilityCalibrator` com métodos `none`, `temperature` e `isotonic`;
- temperature scaling ajustada por minimização de NLL no bloco de validação;
- isotonic one-vs-rest por classe, com renormalização e fallback para classe
  ausente;
- serialização JSON versionada (`b12_calibration_v1`), hash SHA-256 e roundtrip;
- `compare_calibration_methods`, que escolhe o método pelo menor Brier de
  validação, usa ECE como desempate e avalia o teste somente depois da escolha.

O calibrador nunca recebe o bloco de teste no ajuste. Essa propriedade é
testada explicitamente com rótulos de teste alterados sem mudança do método
selecionado.

### 3.2 Interface de inferência calibrada

`ai/calibrated_ensemble.py` adiciona `CalibratedEnsembleModel`, um wrapper que
carrega `EnsembleModel` + `calibration.json` e retorna ação/confiança
calibradas. Qualquer schema inválido, probabilidade não finita, soma diferente
de 1 ou erro de carregamento resulta em `hold/0.5`, preservando o fail-closed.
O wrapper não foi conectado ao runtime ativo; ele é uma interface de pesquisa
pronta para a VPS.

### 3.3 Harnesses versionados

| Arquivo | Função |
| --- | --- |
| `scripts/research/b12_data_audit.py` | Audita proveniência, cobertura, labels por horizonte, NaN/infinitos e artefatos |
| `scripts/research/b12_calibration_study.py` | Treina Ensemble real, ajusta calibração na validação e avalia teste |
| `scripts/research/b12_confidence_threshold_study.py` | Mede cobertura, F1, retorno líquido e Sharpe por threshold |
| `scripts/homologation/b12_calibrated_integration_evidence.py` | Integra candidato calibrado com votação, G5 e G1–G12 |

Todos os scripts gravam JSON sem segredos, com `mainnet_used=false`,
`orders_submitted=0` e `models_promoted=0`.

## 4. Resultado da calibração em dados reais

Split: 60% treino, 20% validação, 20% teste, com purge e embargo de 3 barras.
Treino: 20.566 linhas; validação: 6.854; teste: 6.857 por símbolo.

### 4.1 BTCUSDT

| Variante | Brier val. | ECE val. | F1 val. | Brier teste | ECE teste | F1 teste | BSS climatologia teste |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Sem calibração | 0,610417 | 0,030297 | 0,366371 | 0,625372 | 0,034751 | 0,362486 | -0,003986 |
| Temperature | 0,610246 | 0,027126 | 0,366371 | 0,625064 | 0,032402 | 0,362486 | -0,003491 |
| Isotonic (selecionada) | 0,602979 | 0,005205 | 0,337949 | 0,620520 | 0,015796 | 0,337753 | 0,011259 |

A temperatura ajustada foi `T=1,0261`, praticamente neutra. A isotonic foi
selecionada na validação e, no teste, reduziu Brier em `-0,004853`, ECE em
`-0,018955` e F1 em `-0,024733`.

### 4.2 ETHUSDT

| Variante | Brier val. | ECE val. | F1 val. | Brier teste | ECE teste | F1 teste | BSS climatologia teste |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Sem calibração | 0,598227 | 0,029065 | 0,323221 | 0,579592 | 0,028769 | 0,334298 | -0,005613 |
| Temperature | 0,597755 | 0,021248 | 0,323221 | 0,579568 | 0,026775 | 0,334298 | -0,005570 |
| Isotonic (selecionada) | 0,591419 | 0,005394 | 0,326484 | 0,574929 | 0,012001 | 0,333667 | 0,056020 |

A temperatura ajustada foi `T=1,0701`. A isotonic reduziu Brier em `-0,004663`,
ECE em `-0,016768` e F1 em `-0,000630`.

### 4.3 Leitura correta

A calibração melhorou a qualidade probabilística: Brier e ECE caíram nos dois
ativos, e o BSS contra climatologia saiu de negativo para positivo. Isso não é
edge econômico. O F1 caiu ligeiramente, e o retorno líquido continuou negativo:

| Símbolo | Sharpe bruto | Sharpe calibrado | Retorno líquido bruto | Retorno líquido calibrado |
| --- | ---: | ---: | ---: | ---: |
| BTCUSDT | -11,022 | -9,006 | -6,421 | -5,250 |
| ETHUSDT | -7,602 | -6,915 | -7,481 | -6,806 |

A conclusão é deliberadamente conservadora: a calibração é útil para medir
confiança e reduzir overconfidence, mas não cria skill econômico. O gate de
Brier skill mínimo de 0,02 foi superado na validação (`0,0289` nos dois ativos),
mas no teste o BTC ficou em `0,0113` e o ETH em `0,0560`. Como o teste é único,
o retorno líquido é negativo e o walk-forward multi-fold ainda não foi
executado, nada é promovido.

## 5. Efeito do limiar de confiança

O estudo de threshold escolheu o limiar pelo maior Sharpe de validação e
reportou o teste depois. O resultado positivo só aparece com cobertura
praticamente nula:

| Símbolo | Variante | Threshold escolhido | Cobertura no teste | Sinais no teste | Sharpe teste |
| --- | --- | ---: | ---: | ---: | ---: |
| BTCUSDT | Bruto | 0,80 | ~0,0001 | 1 | 1,057 |
| BTCUSDT | Calibrado | 0,75 | ~0,0003 | 2 | 1,359 |
| ETHUSDT | Bruto | 0,80 | ~0,0001 | 1 | 0,755 |
| ETHUSDT | Calibrado | 0,65 | ~0,0003 | 2 | 1,121 |

Esses números não são promovíveis: um ou dois trades não têm poder estatístico,
e o próprio grid mostra Sharpe fortemente negativo em coberturas usuais
(0,35–0,55). O estudo serve para mostrar que a calibração desloca a confiança e
que um threshold alto pode “esconder” a falta de edge reduzindo a amostra.

## 6. Integração com votação e G1–G12

Foram exercitados quatro cenários por símbolo:

| Cenário | Voto | G5 | Entrada completa |
| --- | --- | --- | --- |
| Última barra do teste, baixa confiança | HOLD | Falha por `vote_low_confidence_hold` | Bloqueada em G4 |
| Barra de maior confiança calibrada | BUY | Passa em `vote_ready` | Bloqueada em G4 |
| Apenas Ensemble (cobertura 40%) | HOLD | Falha por `insufficient_model_coverage` | Bloqueada em G4 |
| Desacordo sintético Transformer/LSTM | HOLD | Falha por `model_disagreement` | Bloqueada em G4 |

A última barra calibrada teve confiança `0,4287` no BTC e `0,4237` no ETH,
abaixo do threshold operacional `0,60`; G5 corretamente virou HOLD. A barra de
maior confiança teve `0,7697` no BTC e `0,6965` no ETH; G5 aceitou, mas G4
bloqueou porque o candidato não é `production_eligible`. Isso prova que a
calibração não contorna a aprovação de modelo nem a autorização de produção.

## 7. Testes e reprodutibilidade

`tests/test_b12_calibration.py` cobre:

1. rejeição de probabilidades inválidas;
2. redução de Brier/ECE em dados superconfiantes;
3. normalização da isotonic;
4. seleção de método sem usar rótulos de teste;
5. roundtrip e hash do artefato JSON;
6. mínimo de amostras de validação;
7. split com purge/embargo e ausência de sobreposição;
8. determinismo do treino Ensemble com a mesma seed;
9. wrapper calibrado usando exatamente o calibrador ajustado.

Resultado: **9 passed**. A regressão focada com
`test_model_validation`, `test_model_voting`, `test_training_pipeline`,
`test_b6_*` e `test_b11_autonomous_engine_qualification` passou com
**57 passed**. A regressão completa com PostgreSQL/Redis será registrada na
seção 10 após a execução.

## 8. Arquivos novos/alterados

| Arquivo | Natureza |
| --- | --- |
| `learning/calibration.py` | Núcleo de calibração pós-treino |
| `ai/calibrated_ensemble.py` | Wrapper de inferência calibrada |
| `scripts/research/b12_data_audit.py` | Auditoria de dados/artefatos |
| `scripts/research/b12_calibration_study.py` | Estudo de calibração real |
| `scripts/research/b12_confidence_threshold_study.py` | Estudo de threshold/custos |
| `scripts/homologation/b12_calibrated_integration_evidence.py` | Integração votação/gates |
| `tests/test_b12_calibration.py` | 9 testes dedicados |
| `docs/evidence/b12_*.json` | Evidências reproduzíveis |
| `docs/ENGINEERING_B12_*.md` | Plano, relatório e transição VPS |

Nenhum modelo ativo, gate, adapter de exchange ou configuração live foi
alterado.

## 9. Riscos, limites e blockers

| ID | Risco/Bloqueio | Estado | Impacto |
| --- | --- | --- | --- |
| B12-MODEL | Nenhum modelo real `production_eligible` | ABERTO | G4 bloqueia autonomia; Brier/ECE não provam edge |
| B12-NEURAL | Transformer/LSTM são sintéticos e regressão de retorno, não classificadores calibrados | ABERTO | Calibração de probabilidades neurais exige retreino com alvo de 3 classes |
| B12-VPS | VPS não provisionada | ABERTO | Sem latência, throughput, soak, backup/restore ou shadow real |
| B12-ARTIFACT | RF joblib tem ~195 MB por símbolo | ABERTO | Não versionar no Git; transportar por object storage/compressão |
| B12-ISOTONIC | Isotonic pode superajustar validação pequena | MITIGADO PARCIAL | A validação tem 6.854 linhas e o teste é separado; ainda requer walk-forward |
| B12-TEST | Teste único 2025 pode não representar regimes futuros | ABERTO | Necessário walk-forward multi-fold e VPS |
| B12-LIVE | Live/Mainnet proibidos | ABERTO | Exige autorização humana explícita e qualificação operacional |

## 10. Regressão completa

Com `TEST_DATABASE_URL`, `ZIA_REDIS_TEST_URL` e as credenciais de `~/.zia/b4.env`
carregadas, a suíte completa terminou em 140,58 s:

```
785 passed, 2 warnings in 140.58s (0:02:20)
```

Isso corresponde aos 776 testes da B11 mais os 9 testes B12, sem falhas e sem
skips. Os dois warnings são de depreciação do Starlette/TestClient, não
relacionados à B12.

## 11. Conclusão

A B12 entregou o mecanismo de calibração, a evidência em dois ativos reais, o
teste de confiança/custos e a integração com votação/gates. O resultado
empírico é útil justamente porque é negativo para promoção: a isotonic melhora
Brier/ECE, mas não sustenta retorno líquido positivo, e os thresholds que
mostram Sharpe positivo têm cobertura de 1–2 trades. A produção permanece
`BLOCKED`; a próxima unidade é VPS shadow/paper e retreino neural real com alvo
de classificação.

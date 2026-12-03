# Estudo de calibração e features — BTCUSDT 1h (B6 sobre o dataset real do B1)

- **Data:** 2026-12-01
- **Dados:** `data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz` — 34.319 barras, 2022-01-01T00:00Z a 2025-11-30T23:00Z
- **Splits:** treino 60% / validação 20% / teste 20%, cronológicos, com purga de 3 barras e embargo, idênticos a `train_oos`
- **Reprodutibilidade:** seed 42; duas execuções do pipeline de produção produziram métricas idênticas (F1 0,36637; Sharpe 0,08983; Brier 0,62537; ECE 0,03475)
- **Artefatos:** `docs/reports/btc_calibration_study.json`, `docs/reports/btc_position_rule_study.json`, `docs/reports/btc_horizon_label_sweep.json`

## Resposta curta

**O ECE já passa com folga (0,0348 contra limite de 0,10). O gate de Brier não pode ser passado como está escrito — ele é matematicamente inatingível para três classes — e o modelo, medido honestamente, tem skill próximo de zero (~1%).** Ajustar hiperparâmetros não resolve isso; o problema é de definição de gate e de ausência de sinal preditivo, não de calibração.

## 1. Por que 0,2 é impossível

O Brier multiclasses é `média(Σ_k (p_k − y_k)²)`. Para três classes:

| Preditor | Brier |
|---|---|
| Pior caso (probabilidade 1 na classe errada) | 2,0000 |
| Uniforme (1/3, 1/3, 1/3) | 0,6667 |
| Climatologia (prior do treino: 0,421 / 0,172 / 0,407) | 0,6278 |
| **Modelo de produção (teste)** | **0,6254** |

Para atingir Brier 0,2 é preciso `Σ p_k² ≈ 0,8`, isto é, probabilidades médias em torno de **(0,9; 0,05; 0,05)**. Em direção de preço horária de BTC, essa confiança não existe em nenhuma literatura séria. Em termos de skill, o gate exige:

```
BSS necessário = 1 − 0,2 / 0,6278 = 0,681
```

Ou seja, **68% de redução de Brier** sobre a climatologia. Modelos publicados de direção de cripto entregam BSS entre 1% e 5%. O gate não estava "difícil": estava mal especificado — herdado de um problema binário, onde 0,2 faz sentido.

## 2. Baselines no bloco de teste (6.824 barras)

| Baseline | Brier | ECE | F1 macro | Sharpe |
|---|---|---|---|---|
| Uniforme | 0,66667 | 0,0774 | 0,1941 | −0,09 |
| Climatologia (prior) | 0,62322 | 0,0050 | 0,1992 | +0,08 |

O baseline de climatologia tem **ECE 0,005** — melhor que o modelo. Isso é esperado: prever sempre a mesma distribuição é perfeitamente calibrado por construção. **ECE baixo não é evidência de qualidade**; é evidência de honestidade das probabilidades. Foi por isso que ECE 0,035 conviveu com Brier 0,625 sem contradição: o modelo é *calibrado*, mas *sem informação*.

## 3. Experimentos de features e calibração (teste, 6.824 barras)

| Exp. | Features | Modelo | Brier | BSS vs prior | ECE | F1 | Sharpe |
|---|---|---|---|---|---|---|---|
| E0 | 10 (produção) | RF200 + XGB200 d4 | 0,62602 | +0,0029 | 0,0371 | 0,3606 | −11,29 |
| E1 | 23 (estendidas) | RF200 + XGB200 d4 | 0,62363 | +0,0067 | 0,0340 | 0,3579 | −9,79 |
| E2 | 23 | RF300 leaf40 + XGB400 d3 | 0,63496 | −0,0114 | 0,0192 | 0,3845 | −8,73 |
| E3 | 23 | XGB500 d3 regularizado | 0,62201 | +0,0093 | 0,0253 | 0,3690 | −8,89 |
| E5 | 23 + isotônica na validação | RF200 + XGB200 d4 | **0,62160** | **+0,0099** | 0,0213 | 0,3295 | −9,00 |
| E6 | 23 + isotônica | RF300 leaf40 + XGB400 d3 | 0,63106 | −0,0052 | 0,0150 | 0,3290 | −5,69 |

Features estendidas: `return_6/12/24`, `vol_24`, `vol_regime`, `dist_ema200`, `stoch_k`, `vwap_gap`, `signed_volume`, `range_vs_atr`, `body_vs_range`, `hour_sin/cos`.

Leituras:
1. **Features novas ajudam pouco e de forma consistente**: E1 melhora Brier em 0,0024 e ECE em 0,003 sobre E0.
2. **Calibração isotônica reduz ECE pela metade** (0,034 → 0,021) e melhora o Brier em 0,0020, mas **piora o F1** (0,358 → 0,330) porque suaviza as probabilidades e desloca o argmax. Confirma o trade-off: calibração melhora probabilidade, não decisão.
3. **O melhor Brier obtido (0,6216) equivale a ~1% de skill.** Não é ruído de tuning; é o teto informacional das features atuais.

## 4. Por que o Sharpe é catastrófico

O custo assumido é 15 bps por turnover (10 bps de taxa + 5 bps de slippage). O movimento absoluto médio por barra é **0,52%**, mas o *turnover* do argmax horário é de 0,265 por barra — o modelo troca de lado a cada ~4 horas. Multiplicando: o atrito consome uma fração enorme do movimento.

| Regra de posição | Exposição | Turnover/barra | Trades | Sharpe |
|---|---|---|---|---|
| argmax puro | 100% | 0,265 | 1.808 | −9,01 |
| confiança ≥ 0,50 | 18,3% | 0,230 | 1.570 | −6,46 |
| confiança ≥ 0,55 | 3,7% | 0,060 | 407 | −4,62 |
| confiança ≥ 0,60 | 2,1% | 0,034 | 231 | −3,52 |
| margem buy−sell ≥ 0,20 | 6,7% | 0,097 | 662 | −6,32 |

Filtrar confiança **reduz o Sharpe negativo mas nunca o torna positivo**: no melhor caso (confiança ≥ 0,60) o resultado líquido é −0,329 com 231 trades, dos quais 0,347 é custo — ou seja, **bruto ≈ +0,017, líquido negativo**. O sinal não paga o próprio pedágio.

## 5. Varredura de horizonte e limiar de rótulo (12 configurações)

| Config | Brier | BSS vs prior | ECE | F1 | Sharpe argmax | Sharpe conf ≥ 0,55 |
|---|---|---|---|---|---|---|
| h3 / ±0,1% (atual) | 0,62363 | +0,0067 | 0,0340 | 0,3579 | −9,78 | −7,30 |
| h3 / ±0,3% | 0,61521 | +0,0515 | 0,0316 | 0,3709 | −11,16 | −17,16 |
| h12 / ±0,1% | 0,57783 | +0,0045 | 0,0334 | 0,3371 | −5,32 | −2,03 |
| **h12 / ±0,3%** | 0,65196 | +0,0060 | 0,0415 | 0,3830 | −4,34 | **+0,52** |
| h24 / ±0,1% | 0,55695 | −0,0060 | 0,0390 | 0,3340 | −3,57 | −2,25 |
| h24 / ±0,3% | 0,63083 | −0,0107 | 0,0438 | 0,3402 | −2,83 | −2,29 |

**Achado importante, mas não promovível:** a configuração h12/±0,3% com filtro de confiança 0,55 atinge Sharpe **+0,52** (382 trades, líquido +0,197), tecnicamente acima do gate de 0,5. Contudo:

- é **1 acerto em 12 configurações testadas** — inflação de seleção múltipla evidente;
- o BSS continua ~0,006 (praticamente sem skill probabilístico);
- foi medido em um único bloco de teste, **sem walk-forward** nos 3 folds que o gate exige;
- o resultado bruto é 0,197 + 0,382 de custo ≈ 0,58 em ~7 meses de teste: frágil.

Promover isso seria exatamente o erro que o MASTER PROMPT proíbe: transformar um resultado de varredura em "modelo aprovado". Fica registrado como **hipótese para a próxima rodada**, não como artefato.

## 6. O que foi implementado nesta rodada (aditivo, sem relaxar gate)

| Arquivo | Mudança |
|---|---|
| `learning/probability_skill.py` (novo) | `uniform_brier`, `climatology_brier`, `label_priors`, `brier_skill_score` |
| `learning/model_validation.py` | `probability_metrics(..., reference_priors=None)` passa a devolver `baseline_brier_uniform`, `baseline_brier_climatology`, `brier_skill_uniform`, `brier_skill_climatology`, `reference_priors`; climatologia degenerada (uma classe) retorna skill 0,0 em vez de erro |
| `learning/training_pipeline.py` | `train_oos(..., min_brier_skill=None)`; quando definido, exige skill ≥ limiar em validação **e** teste; `reference_priors` vem das priors de **treino** (sem vazamento). Default `None` = comportamento anterior preservado. CLI: `--min-brier-skill` |
| `scripts/dataset/validate_ingested_dataset.py` | evidência passa a imprimir `baseline_brier_climatology` e `brier_skill_climatology` |
| `tests/test_probability_skill.py` (novo) | 8 testes: matemática dos baselines, sinal do skill, priors de referência, ausência de vazamento, rejeição de limiar inválido |
| `scripts/research/*` | três scripts de estudo reproduzíveis (calibração, regra de posição, varredura) |

Nenhum limiar existente foi alterado. Nenhum artefato foi promovido. Suíte: **538 passed, 2 skipped**.

## 7. Gate de skill — APROVADO E ATIVADO (2026-12-03)

O usuário aprovou a troca em 2026-12-03. O código passou a refletir isso:
`train_oos(min_brier_skill=0.02)` é o **default**, `max_brier=None` (Brier segue
registrado no metadata, mas não é mais gate) e o walk-forward também é avaliado por skill,
com `reference_priors` das priors de treino de cada fold. Tabela original da proposta:

Substituir o critério absoluto por um critério de skill, mantendo o ECE:

| Critério atual | Proposta | Justificativa |
|---|---|---|
| `brier < 0,2` (validação, teste e walk-forward) | `brier_skill_climatology ≥ 0,02` (2%) | 2% de skill é ambicioso e verificável; 0,2 absoluto exige 68% |
| `ece ≤ 0,10` | mantido | já é o critério correto para calibração |
| — | `brier` continua registrado no metadata | rastreabilidade histórica, sem virar gate |

Com essa régua, o melhor candidato atual (BSS 0,0099) **ainda seria rejeitado** — o que é o comportamento correto: o gate passa a medir a coisa certa e continua reprovando o modelo. Não estou pedindo para afrouxar; estou pedindo para medir skill em vez de um número absoluto sem sentido para três classes.

**Não vou ativar `min_brier_skill` por default sem a sua decisão explícita**, porque mudar gate é decisão de governança, não de engenharia.

## 8. Próximos passos técnicos recomendados

1. **Meta-labeling / triple-barrier**: separar "direção" de "vale operar"; o filtro de confiança já mostrou que a maior parte do ganho está em *não* operar.
2. **Rótulo com custo embutido**: exigir movimento > 15 bps para rotular buy/sell, alinhando rótulo e atrito (a varredura sugere que ±0,3% em 12 h é o ponto de partida).
3. **Walk-forward dedicado** para a regra seletiva h12/±0,3% antes de qualquer promoção.
4. **Custos por par e por regime** em vez dos 15 bps fixos.
5. Reavaliar o gate de Sharpe (0,5) junto com o de Brier, pelo mesmo motivo: sem regra seletiva, o argmax horário é inviável por construção.

## 9. Walk-forward da hipótese h12 (2026-12-03)

Protocolo fixado **antes** de rodar, para não repetir o erro da varredura: 3 folds expanding, purga = embargo = 12 barras, amostragem não sobreposta (1 amostra a cada 12 h), horizonte 12 h, rótulo ±0,3%, filtro de confiança **0,55 fixo** (herdado do estudo anterior, não escolhido aqui), custo 15 bps por turnover. Controle: 500 estratégias com as mesmas posições permutadas no tempo (mesmo número de trades), para estimar p-valor.

**Erro corrigido durante o estudo:** a primeira execução anualizou o Sharpe com `sqrt(24×365)` mesmo amostrando a cada 12 h, inflando o resultado em **3,46×** (fold 2 aparecia com 8,31). A anualização correta para amostragem de 12 h é `sqrt(730)`. Os números abaixo já são os corrigidos.

| Fold | Período de teste | BSS | Brier | ECE | Sharpe seletivo | Trades | p-valor | Sharpe argmax |
|---|---|---|---|---|---|---|---|---|
| 1 | 2023-12-21 → 2024-08-13 | 0,0255 | 0,6418 | 0,0309 | 0,88 | 58 | 0,076 | −2,65 |
| 2 | 2024-08-14 → 2025-04-07 | 0,0651 | 0,6123 | 0,0331 | 2,40 | 59 | 0,000 | +0,90 |
| 3 | 2025-04-08 → 2025-11-30 | 0,0108 | 0,6449 | 0,0321 | 0,075 | 22 | 0,160 | −1,85 |

Agregado: Sharpe médio por fold **1,118**, Sharpe pooled **1,379**, BSS médio **0,0338**, 3 de 3 folds positivos. Argmax pooled: **−1,186**.

### Leitura honesta

1. **O sinal sobrevive, mas é frágil.** O filtro de confiança transforma um argmax sistematicamente perdedor (−1,19 pooled) em algo positivo (1,38 pooled). Isso é consistente com o achado anterior: a informação está em **não operar**, não em prever direção.
2. **A significância estatística não se sustenta nos três folds.** Apenas o fold 2 tem p < 0,05 (p = 0,000); fold 1 fica em 0,076 e fold 3 em 0,160, com só 22 trades — amostra pequena demais para inferência.
3. **Decaimento em 2025.** BSS cai de 0,065 (fold 2) para 0,011 (fold 3), abaixo do limiar de 0,02. O edge aparente não é estável no tempo.
4. **O gate agregado passaria, o gate por fold não.** BSS médio 0,0338 ≥ 0,02 e Sharpe pooled 1,379 > 0,5, mas o fold 3 reprova em ambos (0,0108 e 0,075). Promover com base na média seria esconder a degradação recente.

### Veredito

**Não promovido.** A hipótese h12 deixa de ser "achado de varredura" e passa a ser "candidato com evidência parcial": ganho real de regra de posição, significância insuficiente, degradação no fold mais recente. O próximo passo correto não é afrouxar o gate, é **aumentar a amostra OOS** (mais folds, mais símbolos: ETHUSDT já está ingerido) e exigir consistência por fold, não média.

Evidência bruta: `docs/reports/btc_walk_forward_h12.json`. Script: `scripts/research/walk_forward_h12.py`.

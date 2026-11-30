# B6 — Harness de treino com dataset sintético determinístico

Data: 2026-11-30T19:26Z · Ambiente: Sandbox Manus (aarch64) · Módulo:
`learning/synthetic_dataset.py` · Harness:
`scripts/homologation/b6_training_harness.py`

## Por que existe

O treino (`learning/training_pipeline.train_oos`) depende do dataset OHLCV
autorizado do **B1**, que ainda não foi definido. Isso deixava o caminho de
treino → validação → gates → registry sem exercício ponta a ponta em dados
novos. O harness fecha essa lacuna com dados **sintéticos**, explicitamente
rotulados como não-evidência de performance.

## O que foi entregue

**Gerador** (`learning/synthetic_dataset.py`):

- random walk log-normal com regimes alternados de deriva e volatilidade
  (`regime_cycles`), o que evita série degenerada (tendência única ou ruído puro);
- wick proporcional à volatilidade da barra, garantindo
  `low <= min(open, close) <= max(open, close) <= high`;
- índice UTC em grade fixa, sem gaps nem duplicatas;
- `synthetic_fingerprint()` — SHA-256 canônico do CSV, para provar
  reprodutibilidade byte a byte;
- parâmetros validados (rows ≥ 200, seed ≥ 0, preço/volatilidade positivos).

**Harness** (`scripts/homologation/b6_training_harness.py`):

- gera o CSV, cria um registry SQLite isolado, roda `train_oos` real (features,
  EnsembleModel, walk-forward, gates) e devolve JSON com fingerprint, métricas,
  decisão, hash do artefato e versão ativa;
- `--repeat N` treina N vezes e compara fingerprints, decisões e F1 — falha se
  houver qualquer divergência;
- verifica coerência do gate: artefato persistido **se e somente se** decisão
  `promoted`, e `active_version` só existe quando promovido;
- banner explícito em stderr: dataset sintético, não é evidência de mercado.

## Evidência de execução

`python scripts/homologation/b6_training_harness.py --rows 900 --seed 42 --repeat 2`

| Campo | Execução 1 | Execução 2 |
| --- | --- | --- |
| Fingerprint do dataset | `8c761c79d9f1…` | `8c761c79d9f1…` |
| Decisão | `rejected` | `rejected` |
| F1 macro (validação) | 0,3858 | 0,3858 |
| Brier | 0,4591 | 0,4591 |
| ECE | 0,1162 | 0,1162 |
| Artefato persistido | não | não |
| Tempo | 7,95 s | ~8 s |

`status=PASSED`, `deterministic=true`, `gates_consistent=true`.

### O gate não é carimbo

Três seeds independentes, mesmos parâmetros:

| Seed | Decisão | F1 | Brier | Sharpe proxy |
| --- | --- | --- | --- | --- |
| 1 | `rejected` | 0,395 | 0,543 | 4,73 |
| 2 | `rejected` | 0,431 | 0,552 | 6,04 |
| 3 | `rejected` | 0,422 | 0,644 | -0,21 |

Todos rejeitados por calibração (Brier acima do limite de 0,20), apesar de
Sharpe proxy alto em duas seeds — exatamente o comportamento desejado: retorno
aparente sem calibração confiável não promove modelo. Um dataset sintético
aleatório **não deve** ser promovido, e não foi.

## Testes

`tests/test_b6_synthetic_harness.py` — 5 testes:

1. determinismo por seed (frames idênticos e fingerprint igual; seed diferente muda);
2. invariantes OHLCV e grade UTC sem gaps;
3. CSV aceito por `load_ohlcv` + `validate_ohlcv(require_closed=True, reject_gaps=True)`;
4. validação de parâmetros inválidos;
5. treino real duas vezes: mesmo fingerprint, mesma decisão, mesmo F1, gate coerente
   e registry concordando com o artefato.

## Limites

- **Não substitui B1.** Métricas aqui não medem edge de mercado; servem para
  provar que o pipeline roda, é reprodutível e respeita os gates.
- O registry do harness é SQLite temporário, descartado ao final (`--keep` preserva).
- Promoção real continua exigindo dataset autorizado, `dataset_sha256` registrado
  e as métricas OOS do walk-forward.

# B1 — Ingestão executada: Binance public archive (spot, 1h, 2022-01 → 2025-11)

Data: 2026-11-30T22:13Z · Ambiente: Sandbox Manus (aarch64) · Script:
`scripts/dataset/fetch_binance_archive.py` · Fonte: `data.binance.vision`
(sem chave, sem autenticação) · Manifesto versionado:
`data/manifests/binance_spot_1h_2022-01_2025-11.json`

## Resultado

| Símbolo | Meses | Barras | Esperado | Gaps | Cobertura | `dataset_sha256` |
| --- | --- | --- | --- | --- | --- | --- |
| BTCUSDT | 47 | 34.319 | 34.320 | 1 | 0,999971 | `ea0a3382086f8fba…` |
| ETHUSDT | 47 | 34.319 | 34.320 | 1 | 0,999971 | `90a7afa552a1ab37…` |

- 94 arquivos ZIP baixados e convertidos (2 símbolos × 47 meses), **176,7 s**.
- 0 meses ausentes; 0 duplicatas; índice monotônico em UTC.
- Total em disco: 7,3 MB (ZIPs + `.csv.gz` por mês + consolidado).
- Intervalo coberto: `2022-01-01T00:00Z` → `2025-11-30T23:00Z`.

### O gap é real e compartilhado

Ambos os símbolos têm exatamente **1 hora faltante: `2023-03-24T13:00Z`**
(743 de 744 barras em março/2023). Como o buraco é idêntico em dois pares
independentes, é falha da exchange, não do parser — e ficou documentado no
manifesto em vez de silenciosamente interpolado. A cobertura (0,999971) segue
acima do limite de 0,995, então o mês é aceito com registro.

## Formato de armazenamento

`pyarrow` não está no lockfile, então o formato padrão é **`.csv.gz`**
(determinístico: `mtime=0` no gzip, floats com 10 casas). `--format parquet` fica
disponível quando `pyarrow` existir. O loader de treino
(`ai/train_ensemble.load_ohlcv`) foi estendido para aceitar `.csv.gz` — sem isso o
dataset ingerido não seria consumível pelo pipeline.

## Aceitação: treino real sobre o dataset

`train_oos` executado sobre BTCUSDT consolidado (34.319 barras):

| Campo | Valor |
| --- | --- |
| Decisão | **`rejected`** |
| F1 macro (validação) | 0,3664 (≥ 0,35, passa) |
| Sharpe proxy OOS | 0,0898 (< 0,5, falha) |
| Brier | 0,6254 (> 0,2, falha) |
| ECE | 0,0348 (≤ 0,10, passa) |
| Distribuição de classes (treino) | sell 0,421 · hold 0,172 · buy 0,407 |
| Artefato persistido | não (coerente com `rejected`) |

Leitura honesta: o pipeline roda de ponta a ponta em dados reais e o gate
**rejeita** o candidato. Um F1 acima do mínimo com Brier de 0,625 significa que o
modelo ordena classes razoavelmente mas está pessimamente calibrado — exatamente
o caso que o gate existe para barrar. Nada foi promovido; `models/` segue vazio.

## Como reproduzir

```bash
source .venv/bin/activate
python scripts/dataset/fetch_binance_archive.py \
  --symbols BTCUSDT,ETHUSDT --timeframe 1h \
  --start 2022-01 --end 2025-11 \
  --out data/raw/binance/spot \
  --manifest data/manifests/binance_spot_1h_2022-01_2025-11.json
```

Idempotente: ZIPs já baixados não são rebaixados; o SHA-256 fica no manifesto.
`data/raw/` está no `.gitignore` (dataset reproduzível por URL + hash); apenas o
manifesto é versionado.

## Pendências do B1

- [x] fonte, instrumentos, timeframe e período executados conforme a spec
- [x] manifesto com SHA-256 por arquivo e por consolidado
- [x] cobertura ≥ 99,5% e gaps documentados
- [x] `train_oos` executa nos dados reais
- [ ] decisão de produto sobre o gap de `2023-03-24T13:00Z` (manter como está é o
      padrão atual; interpolar nunca é automático)
- [ ] varredura de features/hiperparâmetros para tentar passar o gate de
      calibração — trabalho de modelagem, não de ingestão

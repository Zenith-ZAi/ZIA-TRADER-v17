# ENGINEERING_B6_DATA_QUALITY_REPORT

Data: 2026-12-10 (UTC) · Sandbox Manus · sem commit/push/deploy.
Fonte: Binance public data archive (`data.binance.vision`), spot monthly klines,
1h, 2022-01 → 2025-11. O dataset sintético não foi usado nesta certificação.

## 1. Proveniência

| Campo | BTCUSDT | ETHUSDT |
| --- | --- | --- |
| Provider | `binance` | `binance` |
| Dataset | `spot_monthly_klines` | `spot_monthly_klines` |
| Timeframe | `1h` | `1h` |
| Timezone | UTC | UTC |
| Arquivos mensais | 47 | 47 |
| ZIPs com SHA-256 conferido | 47 | 47 |
| Barras | 34.319 | 34.319 |
| Barras esperadas | 34.320 | 34.320 |
| Gaps documentados | 1 | 1 |
| Cobertura | 0,999971 | 0,999971 |
| `dataset_sha256` canônico | `ea0a3382086f8fba9d734a24073ebef0f7199cce1a4393691fbfdfeea6a10766` | `90a7afa552a1ab3788a54da03108f0303842cec51d533476c28085538fd17950` |

O gap é o mesmo nos dois símbolos: `2023-03-24T13:00Z`. Não houve interpolação
automática. A cobertura permanece acima do mínimo B1 de 0,995.

## 2. Reidratação e conferência

O Sandbox havia perdido `data/raw/` após reset. Os 94 ZIPs e os dois consolidados
foram rebaixados da fonte oficial e comparados ao manifesto original:

- 94/94 hashes de ZIP iguais.
- 94/94 hashes de arquivo `.csv.gz` iguais.
- 2/2 `dataset_sha256` canônicos iguais.
- 68.638 barras totais, 2 gaps compartilhados, nenhum mês ausente.
- `data/raw/` continua fora do Git; o manifesto versionado permanece a
  autoridade de proveniência.

Comando reproduzível:

```bash
cd ~/work/ZIA-TRADER-v17 && source .venv/bin/activate
python scripts/dataset/fetch_binance_archive.py \
  --symbols BTCUSDT,ETHUSDT --timeframe 1h \
  --start 2022-01 --end 2025-11 \
  --out data/raw/binance/spot \
  --manifest data/manifests/binance_spot_1h_2022-01_2025-11.json \
  --format csv.gz
```

## 3. Validação aplicada

`learning/dataset_provenance.py` rejeita:

- provider diferente de `binance`;
- dataset diferente de `spot_monthly_klines`;
- autenticação inesperada ou URL fora de `data.binance.vision`;
- símbolo/timeframe/timezone divergentes;
- arquivo ausente, vazio, com timestamp duplicado ou fora de ordem;
- OHLCV não numérico, preço não positivo, volume negativo ou high/low inválidos;
- candle não fechado;
- hash canônico, linhas, gaps, cobertura, primeira/última barra divergentes do
  manifesto.

O loader também registra o SHA-256 do arquivo consolidado e do manifesto em cada
proveniência de treino.

## 4. Resultado

`DATA QUALITY PASSED` para os dois símbolos. A evidência executável está em
`docs/evidence/b6_data_quality.json`. Nenhum dado sintético foi usado para
substituir o B1.

O manifesto reidratado tem `manifest_sha256` =
`18461be8f1502d51e8c502ff26a04151769ebfa083e5f77ebfc0307b4b81730d`.
A regravação alterou apenas `generated_at` e `elapsed_seconds`; os hashes de
ZIP, os hashes de dados e os dois hashes canônicos permanecem iguais aos do
manifesto original. `data/raw/` continua fora do Git e o manifesto versionado
é a autoridade de proveniência.

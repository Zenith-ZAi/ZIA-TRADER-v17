# B1 — Especificação do dataset autorizado (proposta para aprovação)

Data: 2026-11-30T19:27Z · Status: **APROVADA e EXECUTADA** em 2026-11-30T22:13Z
(ver `docs/ENGINEERING_B1_INGESTION_RUN.md`) — parâmetros abaixo são os vigentes.

## Evidência de acesso (medida neste Sandbox)

O IP do Sandbox está em região restrita para a API da Binance, o que inviabiliza
`api.binance.com` — mas **não** o arquivo público de dados históricos:

| Endpoint | HTTP | Leitura |
| --- | --- | --- |
| `data.binance.vision` (arquivo público) | **200** | acessível, download real validado |
| `api.binance.com/api/v3/time` | 451 | bloqueio regional (API ao vivo) |
| `api.kraken.com/0/public/Time` | 200 | alternativa viável |
| `api.exchange.coinbase.com` | 200 | alternativa viável |
| `api.bitstamp.net` | 000 | timeout |
| `min-api.cryptocompare.com` | 401 | exige chave |

Download de teste: `BTCUSDT-1h-2025-01.zip` → **744 barras horárias**, colunas
no padrão Binance (open_time em µs, OHLC, volume, close_time, quote volume,
trades, taker base/quote, ignore), 44 KB. Sem chave, sem autenticação.

## Proposta

| Parâmetro | Valor proposto | Justificativa |
| --- | --- | --- |
| **Fonte** | Binance public data archive (`https://data.binance.vision`), klines spot mensais | oficial, gratuito, sem chave, sem bloqueio regional; mesmas velas que a exchange usou |
| **Instrumentos** | `BTCUSDT`, `ETHUSDT` | os dois pares mais líquidos; cobrem o conector já homologado; dois ativos permitem validação cruzada sem explodir o volume de dados |
| **Timeframe** | `1h` (primário); `15m` como extensão opcional | o pipeline e o rótulo (`horizon=3`) foram desenhados para 1h; 24/7 sem sessão, sem gap de fechamento |
| **Período** | `2022-01-01T00:00Z` → `2025-11-30T23:00Z` (≈ 47 meses) | inclui bear market (2022), recuperação (2023-24) e 2025; ~34.000 barras por instrumento, suficiente para walk-forward com 3 folds e holdout |
| **Timezone** | UTC, velas fechadas | `close_time` da Binance; nenhuma conversão local |
| **Granularidade do arquivo** | ZIP mensal por símbolo/timeframe | retomável, verificável por SHA-256, ~45 KB/mês a 1h |

### Volume estimado

- 47 arquivos mensais × 2 símbolos = **94 ZIPs**, ~4 MB no total a 1h.
- ~34.000 barras por símbolo; 68.000 no consolidado.
- Parquet final: ~3 MB por símbolo.

### Política de integridade (obrigatória para aceitar o dataset)

1. `open_time` único e estritamente crescente; duplicatas → abortar.
2. Grade horária contínua: gap > 0 barras → registrar no manifesto; se a
   cobertura mensal cair abaixo de **99,5%**, o mês é rejeitado.
3. Nenhum candle aberto: descartar a última barra se `close_time` no futuro.
4. `high >= max(open, close)`, `low <= min(open, close)`, preços > 0 e volume ≥ 0.
5. Manifesto por arquivo com URL de origem, SHA-256 do ZIP e do Parquet,
   contagem de linhas e intervalo coberto.
6. `dataset_sha256` consolidado entra no metadata do treino — é o que amarra
   modelo a dataset no registry.

### Layout de armazenamento (executado)

Formato padrão **`.csv.gz`** (determinístico), com `--format parquet` disponível
quando `pyarrow` estiver instalado. O loader de treino aceita `.csv.gz`.

```
data/raw/binance/spot/BTCUSDT/1h/BTCUSDT-1h-2022-01.zip
data/raw/binance/spot/BTCUSDT/1h/BTCUSDT-1h-2022-01.csv.gz
data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz   # consolidado
data/raw/binance/spot/ETHUSDT/1h/...
data/manifests/binance_spot_1h_2022-01_2025-11.json
```

`data/raw/` fica fora do Git (dataset grande e reproduzível por URL + SHA);
apenas o manifesto é versionado.

### Critérios de aceitação do B1

- [ ] 94 ZIPs baixados com SHA-256 conferido contra o manifesto
- [ ] 2 Parquets consolidados, sem duplicata, monotônicos, UTC
- [ ] cobertura ≥ 99,5% por mês; gaps documentados
- [ ] `validate_ohlcv(require_closed=True, reject_gaps=True, min_coverage=0.95)` passa
- [ ] manifesto versionado e `dataset_sha256` registrado
- [ ] `train_oos` executa nos dados reais e produz relatório de validação

### Alternativas (se a fonte primária for rejeitada)

- **Kraken** (`api.kraken.com`, OHLC público): acessível daqui, 720 velas por
  chamada, exige paginação; menos histórico por requisição.
- **Coinbase Exchange** (`api.exchange.coinbase.com`): acessível, granularidade
  300 s máxima por request; histórico menor.
- **CryptoCompare**: exige chave de API (401 hoje) — só com credencial.

## Decisão

Parâmetros **confirmados pelo proprietário** e executados: 94 arquivos, 47 meses,
2 símbolos, 34.319 barras por símbolo, cobertura 0,999971, 1 gap compartilhado
(`2023-03-24T13:00Z`). Implementação em `scripts/dataset/fetch_binance_archive.py`,
evidência em `docs/ENGINEERING_B1_INGESTION_RUN.md`.

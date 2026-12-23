# ENGINEERING_B5_PERFORMANCE_REPORT

Data: 2026-12-09 (UTC) · Fonte: `position_ledger_v1` + `position_fill_v1`
Conta: `b5-testnet-evidence` · Evidência: `docs/evidence/b5_performance.json`.

## 1. Comando reproduzível

```bash
cd ~/work/ZIA-TRADER-v17
source .venv/bin/activate
PYTHONPATH=. python scripts/analytics/b5_performance_report.py \
  --database-url sqlite:////tmp/zia_b5_testnet_evidence.db \
  --account b5-testnet-evidence \
  --json-out docs/evidence/b5_performance.json
```

O banco é o gerado pela última execução de `b5_testnet_evidence.py`; o script
não inventa amostra: sem fills retorna `status=INSUFFICIENT_DATA`.

## 2. Amostra real

| Métrica | Valor |
| --- | --- |
| Fills | 2 (1 entrada, 1 saída) |
| Símbolo | BTC/USDT |
| P&L líquido realizado | **+0,0266668 USDT** |
| Taxas pagas | 0,0000000 USDT (Testnet) |
| Drawdown máximo (P&L realizado) | 0,0000000 USDT |
| Win rate | 100% (1/1) — sem significância estatística |
| Profit factor | indefinido (nenhuma perda na amostra) |
| Expectância/trade | +0,0266668 USDT |

## 3. Benchmarks

| Estratégia | P&L | Observação |
| --- | --- | --- |
| HOLD (zero exposição) | 0,0000000 USDT | benchmark neutro |
| Buy-and-hold mesma janela | +0,0266668 USDT | primeiro preço de entrada → último de saída |
| Estratégia − buy-and-hold | 0,0000000 USDT | round-trip praticamente no mesmo preço |

A estratégia **não superou** o buy-and-hold nesta amostra; o resultado é
estatisticamente irrelevante (n=1).

## 4. Adaptive Kelly

`DISABLED_INSUFFICIENT_SAMPLES`: exige **30 trades fechados** e **100 fills**;
observado 1 trade e 2 fills. O código mantém o cálculo desabilitado até haver
retornos persistidos verificáveis — nenhum dimensionamento dinâmico é aplicado.

## 4.1 Algoritmos de estratégia (event study sintético)

Comando: `PYTHONPATH=. python scripts/homologation/b5_strategy_benchmark.py
--json docs/evidence/b5_strategy_benchmark.json`. Sinal em `t`, retorno de `t`
para `t+1`, custo de 10 bps por lado.

| Cenário | Sinais buy/sell | Acurácia direcional | Retorno líquido total | Buy-and-hold |
| --- | --- | --- | --- | --- |
| Alta | 32/0 | 56,25% | **−35,37 bps** | +1.967,4 bps |
| Baixa | 0/35 | 45,71% | **−28,65 bps** | −2.402,8 bps |
| Lateral | 7/24 | 38,71% | **−286,85 bps** | −689,1 bps |

O sinal técnico perdeu para os custos nos três cenários; o pullback não disparou
entrada válida nesses dados. Isso é um resultado de teste, não um defeito
mascarado: nenhuma estratégia é promovida com base nele. Limitações: event study
sintético, sem slippage/liquidez, e `sell` tratado como venda, não Spot long-only.

## 5. Por regime e timeframe

`NOT IMPLEMENTED`: não há dataset autorizado nem amostra suficiente para separar
regimes/timeframes. Nenhum número é extrapolado.

## 6. Separação acurácia × lucratividade

- Acurácia preditiva dos modelos neurais: **não medida** (sem artefato ativo).
- Lucratividade financeira: **não comprovada**; o único round-trip real teve
  P&L positivo de 0,0267 USDT, indistinguível de ruído e igual ao buy-and-hold.
- Nenhuma alegação de lucratividade é feita com base nesta amostra.

## 7. Veredito

Pipeline de métricas a partir de fills reais: **PASSED**. Desempenho econômico:
**INCONCLUSIVO / AMOSTRA INSUFICIENTE**.

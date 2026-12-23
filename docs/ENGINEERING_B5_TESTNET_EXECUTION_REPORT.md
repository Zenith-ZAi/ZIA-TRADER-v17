# ENGINEERING_B5_TESTNET_EXECUTION_REPORT

Data: 2026-12-09 (UTC) · Ambiente: **Binance Spot Testnet** (`https://testnet.binance.vision/api`)
Resultado: **PASSED** — 12/12 passos · `mainnet_used=false` · duração 18,439 s.
Evidência bruta redigida: `docs/evidence/b5_testnet_evidence.json`.

## 1. Comando reproduzível

```bash
cd ~/work/ZIA-TRADER-v17
source .venv/bin/activate
set -a && . ~/.zia/b4.env && set +a   # BINANCE_TESTNET_KEY/SECRET (não imprimir)
PYTHONPATH=.:tests python scripts/homologation/b5_testnet_evidence.py \
  > docs/evidence/b5_testnet_evidence.json
```

O script exige chaves de Testnet, recusa Mainnet e registra `environment=binance_spot_testnet`.

## 2. Passos executados

| # | Passo | Resultado | Evidência |
| --- | --- | --- | --- |
| 1 | Conectividade TLS + tempo | PASSED | offset −210 ms, `httpx verified` |
| 2 | Filtros de símbolo | PASSED | `LOT_SIZE` step 0,00001; `PRICE_FILTER` tick 0,01; `NOTIONAL` mín. 5 USDT |
| 3 | Saldos | PASSED | USDT 8459,0648; BTC 1,03276 |
| 4 | Cotação | PASSED | last 47117,97 (exchange tick) |
| 5 | Compra market real | PASSED | ordem `2386971`, `b5-buy-84573e39…`, qty 0,01636 @ 47117,97, comissão 0 |
| 6 | Confirmação de estado da exchange | PASSED | `exchange_status=FILLED` (não presumido por HTTP 200) |
| 7 | Ledger de posição | PASSED | BTC/USDT qty 0,01636, preço médio 47117,97, status `open` |
| 8 | Venda market de fechamento | PASSED | ordem `2387014`, qty 0,01636 @ 47119,60 |
| 9 | P&L e taxas | PASSED | P&L realizado +0,0266668 USDT; taxas 0; 0 posições restantes |
| 10 | Ordem limit | PASSED | ordem `2387020` aberta @ 23558,99 |
| 11 | Cancelamento | PASSED | `exchange_status=CANCELED` |
| 12 | Reconciliação | PASSED | `status=ok`, 0 ordens abertas, posição local zerada |

## 3. Segurança e idempotência

- `client_order_id` único por execução (`b5-buy-…`, `b5-sell-…`).
- Estado real consultado na exchange antes de contabilizar fill.
- Nenhuma ordem foi enviada à Mainnet; `mainnet_used=false` no JSON.
- Credenciais nunca aparecem na evidência (`grep -ci "secret\|api_key"` = 0).
- Kill switch (`EXECUTION_EMERGENCY_DISABLE` / `execution_control_v1`) é
  consultado antes de qualquer submissão; teste dedicado em
  `tests/test_b5_resilience.py`.

## 4. Limitações reais

- **Fill parcial real** não ocorreu nesta execução; o caminho parcial é coberto
  por `test_execution_engine_partial_exit_keeps_position_open` (TESTED), não por
  evento real de exchange.
- A conta de Testnet possui saldos/dust de faucet em vários ativos; a
  reconciliação considera a posição rastreada (BTC/USDT) e não trata dust como
  posição estratégica.
- Comissão da Testnet foi **0**; o cálculo de P&L com taxas é validado por testes
  determinísticos com taxas não nulas.
- Uma execução não valida lucratividade, latência de produção nem slippage.

## 5. Veredito

Conectividade, submissão simulada, confirmação de estado, ledger, fechamento,
ordem limit, cancelamento e reconciliação: **PASSED com evidência real de
Testnet**. A fase B5 como um todo permanece **em andamento** por causa do
bloqueio de modelos neurais ativos e da amostra mínima.

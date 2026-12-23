# ENGINEERING_B5_POSITION_MANAGEMENT_REPORT

Data: 2026-12-09 (UTC) · Fase B5.6 · sem Mainnet.

## 1. Arquitetura

`execution/position_manager.py` é a autoridade de posição. O Redis é cache
acelerador; o PostgreSQL/SQLite é a fonte durável. Toda alteração gera um
`PositionFillV1` imutável com `fill_key` idempotente.

| Componente | Papel | Status |
| --- | --- | --- |
| `PositionLedgerV1` | posição aberta/fechada por conta+símbolo | IMPLEMENTED/TESTED |
| `PositionFillV1` | trilha imutável de entradas/saídas | IMPLEMENTED/TESTED |
| `PositionManager.apply_fill` | preço médio, taxas, P&L, parcial | IMPLEMENTED/TESTED |
| `reconcile_with_balances` | comparação com saldo real | IMPLEMENTED/TESTED |
| `ExecutionEngine._persist_entry/_persist_exit` | integra fill real ao ledger | IMPLEMENTED/TESTED |
| `OrderManager.submit_exit` / `cancel` | saída parcial e cancelamento | IMPLEMENTED/TESTED |

## 2. Regras contábeis

- Preço médio ponderado: `(qtd1·p1 + qtd2·p2) / (qtd1+qtd2)`.
- Taxa de entrada é rateada proporcionalmente na saída parcial.
- P&L realizado = `(preço_saída − preço_médio)·qtd − taxa_saída − taxa_entrada_rateada`.
- Saída parcial mantém `status=open`; saída total fecha (`status=closed`,
  `closed_at`).
- `fill_key` derivado de ordem/quantidade/preço/ação: replay não duplica.

## 3. Evidência de testes

| Teste | O que prova | Status |
| --- | --- | --- |
| `test_weighted_average_partial_exit_and_fees` | preço médio, taxas rateadas, P&L | PASSED |
| `test_duplicate_fill_is_idempotent` | replay não duplica posição/fill | PASSED |
| `test_exit_larger_than_position_is_rejected` | fail-closed contra venda a descoberto | PASSED |
| `test_reconciliation_detects_exchange_deficit` | divergência crítica sem fechar posição | PASSED |
| `test_execution_engine_partial_exit_keeps_position_open` | fill parcial real do engine | PASSED |
| `test_position_survives_restart_and_can_close` | restart + fechamento posterior | PASSED |
| `test_redis_outage_after_fill_keeps_ledger_truth` | cache fora não perde fill | PASSED |

## 4. Evidência Testnet

Compra `2386971` (0,01636 BTC @ 47117,97) → ledger aberto → venda `2387014`
(0,01636 BTC @ 47119,60) → `remaining_positions=0`, P&L +0,0266668 USDT,
taxas 0. Reconciliação `status=ok`, 0 ordens abertas.

## 5. Limitações

- Fill parcial real de exchange não ocorreu na amostra; coberto por teste.
- A reconciliação não transforma dust de faucet em posição estratégica.
- Não há hedge/posição vendida no Spot; o ledger assume fluxo long-only spot.

## 6. Veredito

Gestão de posições, P&L com taxas, saídas parciais, idempotência, restart e
reconciliação: **PASSED**. Sem posições órfãs após reinício nos testes.

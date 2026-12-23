# ENGINEERING B11 — AUTONOMOUS ENGINE QUALIFICATION

Data: 2026-12-14 (UTC) · Ambiente: Manus Sandbox
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem financeira real.

## 1. Veredito executivo

A B11 foi executada sobre a baseline B10 consolidada. O caminho manual completo
`Market Data → Market Context → Model Voting → Trading Decision → Gates G1–G12 →
OrderManager → Exchange Adapter → Execution → Position Ledger → Reconciliation`
foi exercitado com código real na **Binance Spot Testnet**. A execução final
terminou **PASSED**, com `mainnet_used=false`, flags live desligadas e
reconciliação final `ok`.

O caminho **autônomo real** permanece **BLOCKED**: nenhum dos 0/6 modelos reais
é `production_eligible`; portanto G4 recusa qualquer entrada `source="ai"` sem
um conjunto aprovado. Para qualificar o comportamento sem fabricar aprovação,
foram executados 11 cenários reprodutíveis com modelos sintéticos explicitamente
`production_eligible=false`. Todos os cenários terminaram com
`execution_authorized=false`, como esperado.

**B11 engenharia: PASSED. Produção financeira: BLOCKED.** A B11 não promoveu
modelo sintético, não habilitou live trading e não acessou a Mainnet.

## 2. Entregáveis B11

| # | Entregável | Onde está |
| --- | --- | --- |
| 1 | Relatório de implementação | este documento |
| 2 | Arquivos modificados | §5 |
| 3 | Componentes reutilizados | §4 |
| 4 | Componentes ausentes e correções | §6 |
| 5 | Testes PASSED/FAILED/SKIPPED/BLOCKED | §7 |
| 6 | Evidência Testnet | `docs/evidence/b11_testnet_evidence.json`; §8 |
| 7 | Resultados comportamentais da IA | `docs/evidence/b11_ai_behavior.json`; §9 |
| 8 | Relatório de segurança | `docs/ENGINEERING_B11_SECURITY_REVIEW.md` |
| 9 | Blockers de produção | `docs/ENGINEERING_B11_PRODUCTION_BLOCKERS.md` |
| 10 | Avaliação de prontidão B12 | `docs/ENGINEERING_B11_B12_READINESS.md` |

## 3. Fluxo validado

### 3.1 Caminho manual real

O harness `scripts/homologation/b11_testnet_evidence.py` instancia o código atual
`OrderManager → TradingGateEvaluator G1–G12 → RiskAI → ExecutionEngine →
BinanceSpotAdapter → PositionManager/ledger → OrderReconciler`. O modo é manual
(`MANUAL_TRADING_ENABLED=true`, `ORDER_MANAGER_MODE=manual`,
`ORDER_CONFIRMATION_REQUIRED=false`), porque não há modelo real aprovado para
autonomia. O adapter aponta exclusivamente para
`https://testnet.binance.vision/api`.

Antes de cada execução, o harness lista `openOrders` do BTCUSDT e cancela ordens
órfãs de execuções anteriores. Após a venda, o `ExecutionEngine` cancela stops e
alvos remanescentes e devolve `protection_cancel`; o harness confirma que não
restou nenhuma ordem aberta BTCUSDT.

### 3.2 Caminho autônomo

O caminho autônomo foi validado em três camadas:

1. **Model voting**: `aggregate_model_votes` com pesos 0,30/0,30/0,40,
   fail-closed para cobertura insuficiente, conflito, baixa confiança e output
   inválido.
2. **Gates**: G4 recusa voto ausente/não aprovado; G5 recusa voto `hold`,
   divergente ou abaixo do threshold; G2 recusa cotação stale/ausente em
   produção/staging.
3. **Runtime**: os 11 cenários B11 confirmam que nenhum modelo sintético
   autoriza execução. O bloqueio não é convertido em sucesso por fixture.

## 4. Componentes reutilizados

| Componente | Uso na B11 |
| --- | --- |
| `execution/order_manager.py` | submissão manual, saída, confirmação, pré-envio, timestamp de cotação |
| `execution/trading_gates.py` | G1–G12, incluindo G2/G4/G5/G10/G12 |
| `risk/risk_ai.py` | validação de entrada/saída e dimensionamento |
| `execution/execution_engine.py` | execução, persistência, proteção e cancelamento pós-saída |
| `execution/oco_manager.py` | stop/alvo, normalização tick/step/minNotional, cancelamento |
| `execution/binance_adapter.py` | Testnet real, filtros, assinatura, `openOrders`, cancelamento |
| `execution/position_manager.py` | ledger `position_ledger_v1`/`position_fill_v1`, PnL e taxas |
| `core/reconciliation.py` | intents, ordens remotas, proteções e snapshot |
| `database_manager.py` | intents, proteções, posições, equity ledger e snapshots |
| `infra/redis_cache.py` | cache de posição/estado e persistência |
| `core/model_voting.py` | agregação ponderada fail-closed |
| `learning/model_registry.py` | qualificação/ativação de modelos (nenhum real promovido) |
| `security/credential_vault.py` + AWS KMS | credenciais fora do repositório |
| Binance Spot Testnet | exchange real de homologação, nunca Mainnet |

## 5. Arquivos modificados ou criados na B11

### Código de produção

| Arquivo | Mudança B11 |
| --- | --- |
| `execution/trading_gates.py` | G2 exige `quote_observed_at`/`data_quality` em produção/staging; Sandbox mantém compatibilidade explícita |
| `execution/order_manager.py` | `_stamp_quote_observation` ancora timestamp em leitura real de mercado quando o preço vem no payload; chamado em submit, saída manual e `submit_exit` |
| `execution/oco_manager.py` | normaliza stop/alvo com tickSize/stepSize/minNotional; adiciona `cancel_for_symbol` e fallback para adapter sem `cancel_order` |
| `execution/execution_engine.py` | propaga `protection`; cancela proteções órfãs após fill de saída e devolve `protection_cancel`; corrige retorno de fill parcial/pendente |
| `core/reconciliation.py` | reconhece proteções ativas como rastreadas e não as trata como intents comuns sem ordem remota |
| `execution/binance_adapter.py` | `get_open_orders` registra `orderId → symbol`, permitindo cancelar ordens descobertas após restart/limpeza |

### Harnesses, testes e evidência

| Arquivo | Papel |
| --- | --- |
| `scripts/homologation/b11_testnet_evidence.py` | harness Testnet manual com limpeza, compra, proteção, venda, limite, duplicidade, cancelamento, rejeição e reconciliação |
| `scripts/homologation/b11_ai_behavior_evidence.py` | 11 cenários comportamentais de IA, sem treino e sem promoção |
| `tests/test_b11_autonomous_engine_qualification.py` | 7 testes B11 de G2, OCO, reconciliação, adapter e execução |
| `docs/evidence/b11_testnet_evidence.json` | evidência final `result=PASSED` |
| `docs/evidence/b11_ai_behavior.json` | evidência comportamental, 11 cenários, 0 autorizados |

## 6. Componentes ausentes e correções

| ID | Achado | Correção/estado |
| --- | --- | --- |
| B11-F1 | G2 aceitava preço sem timestamp em produção/staging | Corrigido: `quote_timestamp_missing`; timestamp real ancorado pelo OrderManager |
| B11-F2 | Stop/alvo falhavam na Testnet por precisão (`-1111`) | Corrigido: normalização com tickSize/stepSize/minNotional antes das proteções |
| B11-F3 | Proteção não era propagada no retorno da execução | Corrigido: `protection` no resultado |
| B11-F4 | Stops/alvos ficavam órfãos após a saída | Corrigido: `cancel_for_symbol` + `protection_cancel`; evidência confirma 2/2 cancelados |
| B11-F5 | Reconciler tratava proteções como ordens não rastreadas | Corrigido: proteções ativas entram em `protection_client_order_ids`; intents normais continuam fail-closed |
| B11-F6 | `openOrders` não permitia cancelar após restart | Corrigido: adapter registra o símbolo no mapa interno |
| B11-F7 | Limpeza de ordens antigas falhava por chave `orderId` vs `order_id` | Corrigido no adapter e no harness |
| B11-F8 | 0/6 modelos reais `production_eligible` | **Não corrigido por design**; G4 permanece bloqueando autonomia |
| B11-F9 | VPS, soak, latência, throughput, backup/restore real e browser E2E | **Fora do Sandbox**; permanecem blockers de produção |
| B11-F10 | Multi-tenant | Fora do escopo; `TENANT_MODE=single` é o contrato |

## 7. Testes

### 7.1 Evidência de execução

| Suíte | Resultado |
| --- | --- |
| Regressão completa com PostgreSQL, Redis e credenciais reais | **776 passed, 0 failed, 0 skipped** em 136,43 s |
| Testes B11 dedicados | **7 passed** |
| Integrações reais B4/KMS/Testnet/Redis | **31 passed** |
| Harness Testnet B11 | **PASSED**, `mainnet_used=false` |
| Cenários comportamentais B11 | **11 executados, 0 autorizados, 11 fail-closed** |

A regressão foi executada com:

```bash
export TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test
export ZIA_REDIS_TEST_URL=redis://127.0.0.1:6379/15
set -a; . ~/.zia/b4.env; set +a
.venv/bin/python -m pytest -q -rs
```

Sem essas variáveis, 17 testes PostgreSQL são `SKIPPED`; nenhum skip foi
convertido em aprovação. A execução com o ambiente completo não teve skips.

### 7.2 Cobertura B11

| Teste | O que prova |
| --- | --- |
| `test_b11_g2_blocks_missing_quote_timestamp_in_production_and_staging` | G2 fail-closed em produção/staging |
| `test_b11_g2_accepts_timestamped_quote_and_rejects_stale_quote` | timestamp válido passa; stale falha |
| `test_b11_oco_normalizes_stop_and_take_profit_before_protection_orders` | tick/step aplicados antes de stop/alvo |
| `test_b11_oco_cancel_for_symbol_closes_all_active_protections` | cancela BTC e preserva ETH |
| `test_b11_reconciliation_recognizes_protections_without_hiding_normal_intents` | proteção não vira falso untracked; intent normal continua attention |
| `test_b11_binance_open_orders_registers_symbol_for_cancel_after_restart` | `openOrders` popula mapa de cancelamento |
| `test_b11_execution_propagates_protection_and_cancels_it_on_exit` | proteção propagada e cancelada no fechamento |

## 8. Evidência Testnet real

Arquivo: `docs/evidence/b11_testnet_evidence.json` · `result=PASSED` ·
`environment=binance_spot_testnet` · `mainnet_used=false` ·
`elapsed_seconds=23.939`.

| Etapa | Resultado | Evidência |
| --- | --- | --- |
| Conectividade | PASSED | TLS verificado, offset de servidor -168 ms, Redis persistente |
| Filtros BTCUSDT | PASSED | stepSize 0,00001000; tickSize 0,01000000; minNotional 5,0 USDT |
| Limpeza de ordens antigas | PASSED | 1 ordem órfã cancelada |
| Compra a mercado | PASSED | ordem `4262955`, 0,01638 BTC @ 46.943,26 |
| Proteções | PASSED | stop `4262962` @ 46.004,39; alvo `4262963` @ 49.290,42 |
| ACK/idempotência de leitura | PASSED | duas leituras `FILLED`, mesmo `order_id` |
| Ledger após compra | PASSED | posição aberta 0,01638 BTC |
| Venda a mercado | PASSED | ordem `4263040`, 0,01638 BTC @ 46.941,78 |
| Cancelamento de proteções | PASSED | 2/2 canceladas; zero ordens abertas BTCUSDT |
| PnL realizado | PASSED | 2 fills; PnL -0,0242424 USDT; taxas 0 |
| Ordem limite | PASSED | ordem `4263067` @ 46.473,83 |
| Duplicidade | PASSED (fail-closed) | segunda submissão bloqueada por G12; 1 única ordem aberta com o client ID |
| Cancelamento | PASSED | `4263067` `CANCELED` |
| Rejeição da exchange | PASSED | `-1013 PERCENT_PRICE_BY_SIDE` em preço cru fora da banda |
| Rejeição local | PASSED | quantidade 0 → `OrderManagerError`, sem `order_id` |
| Reconciliação final | PASSED | `status=ok`, `open_orders_count=0`, sem untracked/unresolved |

O PnL negativo é resultado econômico da amostra, não falha de engenharia. Não há
alegação de lucratividade.

## 9. Comportamento da IA

Arquivo: `docs/evidence/b11_ai_behavior.json` · 11 cenários ·
`execution_authorized=0` · `blocked_fail_closed=11`.

| Cenário | Decisão do modelo | Status | Gate final |
| --- | --- | --- | --- |
| Mercado altista | buy 0,855 | ready | G4 (modelo sintético não aprovado) |
| Mercado baixista | sell 0,853 | ready | G4 |
| Mercado lateral | hold 0,723 | ready | G4 |
| Alta volatilidade | hold 0,345 | low_confidence_hold | G4 |
| Baixa liquidez | hold 0,0 | insufficient_model_coverage | G4 |
| Dados stale | buy 0,855 | ready | **G2 stale_quote** |
| Dados ausentes | buy 0,855 | ready | **G2 invalid_price** |
| Previsões conflitantes | hold 0,0 | model_disagreement | G4 |
| Baixa confiança | hold 0,523 | low_confidence_hold | G4 |
| Output inválido | hold 0,0 | invalid_model_output | G4 |
| Falha de conectividade | buy 0,855 | ready | **G1** |

Os modelos são sintéticos e `production_eligible=false`. O G5 isolado registra
`vote_ready` para altista/baixista, mas a avaliação completa continua bloqueada
por G4. Nenhum cenário habilitou execução.

## 10. Limitações

1. A autonomia real não foi executada porque não existe modelo real aprovado.
2. O Sandbox não substitui VPS para latência, throughput, soak, backup/restore
   ou treino longo.
3. A amostra Testnet é pequena; PnL não é evidência de edge.
4. O harness usa BTC/USDT e uma conta Testnet; outros pares/ativos não foram
   cobertos nesta execução.
5. O frontend não foi validado por navegador E2E nesta fase.

## 11. Conclusão

A B11 corrigiu falhas reais de integração e segurança encontradas no caminho
Testnet, preservou o fail-closed e produziu evidência verificável. O caminho
manual está qualificado em engenharia; o caminho autônomo permanece
deliberadamente bloqueado até que exista modelo real `production_eligible`,
VPS provisionada e autorização explícita. Nenhum commit, push, deploy, Mainnet
ou ordem financeira real foi executado.

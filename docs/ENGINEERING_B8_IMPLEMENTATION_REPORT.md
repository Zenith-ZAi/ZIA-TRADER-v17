# ENGINEERING B8 — IMPLEMENTATION REPORT

Data: 2026-12-12 (UTC) · Ambiente: Manus Sandbox
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · Repositório:
`/home/ubuntu/work/ZIA-TRADER-v17` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem financeira real.

## 1. O que foi finalizado e consolidado

A B7 foi preservada como baseline funcional: dataset B1 BTCUSDT/ETHUSDT com
34.319 barras por símbolo, ledger/risco/Testnet da B5, 0/6 modelos reais
qualificados na B6 e lifecycle simulado da B7. A B8 não recriou o motor, o
`RiskAI`, o `ExecutionEngine`, o registry nem o frontend; ela fechou o boundary
de autorização que estava distribuído entre esses componentes.

O resultado central é um único avaliador determinístico,
`execution/trading_gates.py::TradingGateEvaluator`, que produz um `GateReport`
imutável com G1–G12. O `OrderManager` passou a usá-lo em quatro momentos:

1. `submit` — autorização e gates completos antes de criar pendência.
2. `confirm` — revalidação de entrada ou reexecução da redução.
3. `submit_exit` — redução de posição sem exigir novo voto de modelo.
4. `_execute` — gate de pré-envio imediatamente antes do `ExecutionEngine`.

Nenhum caminho de produto chama `ExecutionEngine.execute_order` diretamente.
O `CoreEngine` e o `SniperEngine` continuam convergindo no mesmo `OrderManager`.

## 2. Arquivos alterados

| Arquivo | Alteração |
| --- | --- |
| `execution/trading_gates.py` | Novo avaliador G1–G12, `GateResult`, `GateReport`, auditoria `SystemLog`, fail-closed e gate de pré-envio |
| `execution/order_manager.py` | Integração do avaliador em `submit`, `confirm`, `submit_exit` e `_execute`; normalização de filtros da exchange; timestamp de cotação; `gate_report` nas pendências e respostas |
| `core/engine.py` | Aprovação explícita de modelos, versões e `production_eligible`; `model_vote` no `market_context`; HOLD quando não há aprovação real |
| `core/sniper_engine.py` | Sniper passa voto ausente/não aprovado; G4/G5 bloqueiam o caminho AI até existir pipeline neural aprovado |
| `tests/test_b8_trading_gates.py` | 19 testes dedicados a G1–G12, BUY/SELL/HOLD, dados inválidos, risco, conta, kill switch, duplicidade, oversell, normalização e auditoria |
| `tests/test_final_safety_gates.py` | Fixture explícita de voto aprovado; nenhum gate foi enfraquecido |
| `docs/evidence/b8_gate_tests.json` | Evidência estruturada dos comandos e contagens |

## 3. Arquitetura de decisão

```
POST /order (manual) ─┐
CoreEngine (AI) ──────┤
SniperEngine (AI) ────┤──> OrderManager.submit
                      │       ├─ autorização early (G9 lógico)
                      │       ├─ normalização stepSize/tickSize/minNotional
                      │       ├─ cotação + timestamp
                      │       ├─ TradingGateEvaluator.evaluate_entry (G1–G12)
                      │       ├─ pendência com gate_report (se confirmação)
                      │       └─ _execute
                      │              ├─ evaluate_pre_send (G1–G12)
                      │              └─ ExecutionEngine.execute_order
                      │                     ├─ kill switch persistido
                      │                     ├─ reconciler idempotente
                      │                     └─ adapter simulado/Testnet
```

O avaliador não envia ordens, não altera posição e não calcula risco novo. Ele
consolida as validações existentes, adiciona as que faltavam no boundary e grava
um evento `TradingGates` no `SystemLog`. Falha de escrita da auditoria vira
`G12 audit_write_failed` e bloqueia a ordem.

## 4. Regras BUY / SELL / HOLD

### BUY

- preço finito e positivo; `data_quality.valid` quando fornecido; cotação dentro
  de `QUOTE_MAX_AGE_SECONDS` quando há timestamp;
- ação/quantidade/símbolo válidos;
- IA exige `signal_validated=true`, `TrendAlignmentFilter.passed=true`,
  confiança mínima e voto `ready` com a mesma ação;
- IA exige aprovação explícita dos três modelos (`approved=true`) e versões
  Transformer/LSTM/Ensemble completas;
- risco, conta, saldo, tenant single, autorização, posição spot, kill switch e
  reconciliação/ledger;
- quantidade normalizada para o step da exchange, sem aumentar o valor pedido;
- deduplicação por símbolo/ação/dono/fonte enquanto a confirmação está pendente.

### SELL

- venda spot exige posição persistida; sem posição, G10 bloqueia e não abre
  short;
- quantidade solicitada não pode exceder a posição; a normalização também não
  pode aumentar a quantidade;
- redução legítima não exige novo voto de modelo (G4/G5 `not_applicable_exit`);
- risco de saída, conta, autorização, kill switch e reconciliação continuam
  obrigatórios;
- a confirmação reexecuta `submit_exit`, em vez de reutilizar um relatório
  antigo como autorização eterna.

### HOLD

O resultado efetivo é `hold` sempre que qualquer gate falha. Isso inclui dados
ausentes/inválidos/expirados, modelo ausente ou não aprovado, voto `hold` ou
conflitante, confiança insuficiente, risco reprovado, conta inválida, modo
incorreto, kill switch ativo, oversell ou reconciliação incompleta.

## 5. Segurança e controles verificados

| Controle | Resultado B8 |
| --- | --- |
| Live/Mainnet | Flags live continuam bloqueadas; nenhum adapter live foi acionado |
| Kill switch | Verificado antes da pendência e novamente no pré-envio |
| Credenciais | Nenhum segredo lido, impresso ou persistido nos testes; skips condicionais preservados |
| Conta/tenant | `TENANT_MODE=single` obrigatório; multi-tenant é recusado no gate e no startup |
| Isolamento por usuário | Decisão single-tenant documentada; todos os principais do deployment compartilham a conta por contrato, não por isolamento multi-tenant |
| Modelo não aprovado | G4/G5 bloqueiam autonomia; runtime sintético permanece inelegível |
| Duplicidade | Pendências deduplicadas por token; idempotência de execução preservada |
| Auditoria | Relatório por gate com IDs, status, motivos e timestamp; falha de log bloqueia |
| Erros | Exceções de risco, normalização, saldo, reconciliação e auditoria resultam em rejeição |

## 6. Defeitos e lacunas remanescentes

1. **Modelos reais ausentes**: nenhum Transformer/LSTM/Ensemble está
   `production_eligible`; a autonomia real permanece BLOCKED por desenho. A B9
   deve investigar os 6 candidatos reprovados e testar o pipeline com artefatos
   aprovados apenas em fixture controlada.
2. **G2 sem timestamp em ordens manuais que trazem preço pronto**: o gate valida
   o preço e aceita timestamp ausente como contrato transitório. A B10 deve
   decidir se a API exigirá cotação observada para ordens manuais.
3. **Multi-tenant**: não implementado por decisão de arquitetura; implantação
   multi-tenant continua recusada.
4. **Testes externos**: 8 skips por AWS KMS/Binance Testnet sem credenciais;
   não foram convertidos em PASSED.
5. **VPS**: latência, throughput, backup e recuperação real não foram medidos no
   Sandbox.

## 7. Registro de testes

| Execução | Comando | Resultado |
| --- | --- | --- |
| Suíte B8 | `.venv/bin/python -m pytest -q tests/test_b8_trading_gates.py` | **19 passed, 0 failed** |
| Foco de segurança | `pytest -q tests/test_b8_trading_gates.py tests/test_final_safety_gates.py tests/test_upgrade2.py tests/test_dynamic_autonomy_gates.py` | **43 passed, 0 failed** |
| Regressão completa | `TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test .venv/bin/python -m pytest -q -rs` | **745 passed, 8 skipped, 0 failed** |

Os 8 skips são condicionais por credenciais ausentes e estão listados em
`docs/evidence/b8_gate_tests.json`. Nenhum skip foi contado como aprovação.

## 8. Recursos do Sandbox

Auditoria B8: 6 vCPU, 13 GiB de RAM total (aproximadamente 11 GiB disponíveis),
34 GiB livres, Python 3.12.3, PostgreSQL 16 e Redis com `PONG`. A regressão
completa levou aproximadamente 2 minutos e 3 segundos. Não houve stress, soak,
treino longo, provisionamento ou deploy.

## 9. Matriz de aceite B8

| Critério | Estado | Evidência |
| --- | --- | --- |
| Gates no Core | PASS | `OrderManager` usa o avaliador nos quatro caminhos |
| BUY em simulação | PASS | Testes B8 e regressão |
| SELL/redução em simulação | PASS | `evaluate_exit`, `submit_exit`, teste de oversell |
| HOLD determinístico | PASS | G2–G12 retornam `hold` com motivo |
| Dados ausentes | PASS | Testes de preço, qualidade e cotação expirada |
| Credenciais inválidas | PASS (falha fechada) | Flags live e autorização; testes externos skipped |
| Risco | PASS | RiskAI + circuit breaker no G7 |
| Kill switch | PASS | G11 antes da pendência e no pré-envio |
| Duplicidade | PASS | Teste de token reutilizado |
| Posição/ledger | PASS | G10, G12, reconciliação e teste de redução |
| Sem bypass crítico | PASS | Nenhuma chamada direta de produto ao executor |
| Regressão | PASS | 745/745 executados, 8 skips condicionais |

**Veredito B8:** implementação e integração **PASSED**; autonomia financeira real
permanece **BLOCKED** por ausência de modelo production-eligible, sem que isso
impeça a continuidade da engenharia B9.

## 10. Próxima fase

A B9 deve auditar Transformer/LSTM/Ensemble, registry, treino, inferência,
votação, aprovação/revogação e fallback; investigar os 6 candidatos B6; usar os
datasets B1 em experimentos curtos; validar BUY/SELL/HOLD/BLOCKED/RECOVERY/
POSITION com exchange simulada; e emitir os cinco relatórios B9. Nenhum artefato
sintético será promovido e nenhuma ordem real será enviada.

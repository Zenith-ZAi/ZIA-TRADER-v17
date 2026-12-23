# ENGINEERING_B13_PHASE_PLAN

**Diretriz:** Post-B12 Engineering Master Directive (B13–B20).  
**Data:** 2026-12-15.  
**Escopo desta entrega:** iniciar B13, não declarar B13–B20 concluídas.

## Baseline consolidado

A B12 entregou calibração pós-treino, wrapper de inferência calibrado, estudos
em BTCUSDT/ETHUSDT reais e integração com votação/G1–G12. Isotonic melhorou
Brier/ECE, mas o retorno líquido permaneceu negativo e nenhum modelo foi
promovido. A regressão completa terminou em **785 passed, 0 failed, 0 skipped**.
Os modelos ativos continuam sintéticos; `production_eligible=false`.

## Definição da B13

**System Logic Completion Audit & Simulated Execution Validation.**

A B13 é a primeira fase da diretriz mestre. Deve produzir evidência de que as
12 cadeias de arquitetura correspondem ao código real, identificar lacunas
concretas e corrigir apenas defeitos comprovados. Não é uma fase de treino
pesado, qualificação operacional ou Mainnet.

## Subfases

| Subfase | Entrega | Status inicial |
| --- | --- | --- |
| B13.0 | Inventário e auditoria completa de módulos, APIs, workers, DB, IA, execução, risco, segurança e frontend | EM_EXECUCAO |
| B13.1 | Matriz das 12 cadeias com origem, destino, contratos, falhas e testes | PENDENTE |
| B13.2 | Diagramas gerados a partir das cadeias auditadas | PENDENTE |
| B13.3 | Correções incrementais de defeitos concretos | PENDENTE |
| B13.4 | Replay controlado com dados reais e execução simulada | PENDENTE |
| B13.5 | Testes focados, regressão e evidências JSON | PENDENTE |
| B13.6 | Relatório de blockers, lacunas e prontidão para B14/VPS | PENDENTE |

## Regras

- Ler/inventariar antes de modificar.
- Não reescrever módulos validados sem defeito concreto.
- Não tratar execução simulada como transação de exchange.
- Não classificar saída neural sintética como probabilidade validada de trading.
- Não usar Mainnet, ordens reais, live trading ou autonomia não aprovada.
- Não executar treino pesado, soak prolongado ou load test pesado.
- Credenciais fora do repositório; nunca imprimir valores.
- Sem commit, push ou deploy.
- Status somente: COMPLETED, PARTIAL, BLOCKED, NOT_IMPLEMENTED,
  VERIFIED_IN_SANDBOX, PENDING_VPS_QUALIFICATION, PRODUCTION_BLOCKED.

## Entregáveis obrigatórios da fase

Auditoria, diagramas, módulos implementados, arquivos modificados, dependências
ausentes, testes focados, evidência real-data, evidência de execução simulada,
blockers e avaliação de prontidão para a próxima fase.

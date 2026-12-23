# ENGINEERING_NEXT_PHASE_ROADMAP

Documento de planejamento **após a B4**. Nenhuma fase foi iniciada: este
documento apenas registra pré-requisitos e ordem sugerida, sujeito à revisão
humana do relatório B4.

---

## 1. Estado consolidado até aqui

| Fase | Escopo | Estado |
| --- | --- | --- |
| B1 | Dataset OHLCV e manifesto | Dataset público ingerido; treino real bloqueado por dados autorizados |
| B2 | Homologação de exchange (Spot Testnet) | Fechado na testnet; migração para cofre concluída na B3 |
| B3 | Cofre KMS e conexão de exchange | Homologado (`649a763`), KMS real validado em ambiente com AWS |
| **B4** | Identidade multi-usuário, sessões e credenciais por usuário | Implementada e testada (`677 passed, 0 skipped`, 31 evidências reais); **aguardando revisão** |

---

## 2. Pendências herdadas da B4 (antes de qualquer B5)

| ID | Pendência | Pré-requisito | Critério de saída |
| --- | --- | --- | --- |
| B4-F1 | Executar testes KMS AWS reais | Credencial AWS + CMK `arn:aws:kms:us-east-2:034926093592:key/68854ab3-...` | **CONCLUÍDO 2026-12-06**: STS/DescribeKey/encrypt/decrypt PASSED, sem SKIPPED |
| B4-F2 | Validar credencial contra Binance testnet real | Chaves de testnet | **CONCLUÍDO 2026-12-06**: `/exchange-credentials/{id}/validate` → `passed=true` com `account_identity` real |
| B4-F3 | Adaptar adapter mainnet para credencial por usuário | Revisão de risco + rearm durável | **CONCLUÍDO 2026-12-08**: fábrica monta live só com gate + armadura + risco; testes de bloqueio negativo PASSED; nenhuma ordem real |
| B4-F4 | Stream de user-data (listenKey) | Decisão de execução real | **CONCLUÍDO 2026-12-08**: `userDataStream.subscribe.signature` (REST listenKey removido, HTTP 410); assinatura real na Testnet; 6 PASSED |
| B4-F5 | Rate limiting distribuído | Infraestrutura de borda/Redis | **CONCLUÍDO 2026-12-08**: Redis 7 local + janela atômica por IP/usuário; 7 PASSED + 11 do `RedisCache` |
| B4-F6 | Expurgo de sessões/refresh expirados | Job agendado | Teste de retenção e execução periódica |

---

## 3. Candidatos para a B5 (em ordem sugerida)

1. **Endurecimento operacional da autenticação** — métricas de
   `reuse_detected`, alertas de lockout, rotação de chaves de cookie e auditoria
   exportável.
2. **Frontend/consumo da API B4** — telas de login, MFA, gestão de credenciais e
   autorização live consumindo cookies/CSRF; nada de token em `localStorage`.
3. **Execução por usuário em testnet** — `ExecutionIdentity` já pronto; falta
   ligar o motor de trading a uma credencial por usuário com RiskManager/AI
   voting preservados e testes de isolamento de ordens.
4. **Observabilidade de execução** — correlação `user_id`/`credential_id` em
   logs, métricas de validação de conexão e latência de exchange.
5. **Homologação live controlada** — somente após B4-F3 e rearm durável, com
   revisão de risco e kill switch testado.

Cada candidato deve passar pelo mesmo protocolo: auditoria inicial → plano →
implementação no sandbox → testes reais por categoria → relatório com
PASSED/FAILED/SKIPPED/BLOCKED/NOT IMPLEMENTED → revisão humana.

---

## 4. Fora de escopo / decisões mantidas

- Multi-tenant permanece recusado (`TENANT_MODE=single`).
- Live trading permanece desligado por padrão até nova homologação.
- Nenhuma rota alternativa de execução será criada.
- Nenhum segredo será exposto ao frontend ou armazenado em claro.

---

## 5. Critérios de entrada para iniciar a B5

- Relatórios B4 revisados e aprovados.
- Suíte completa verde no ambiente de homologação.
- Itens B4-F1 e B4-F2 executados (sem SKIPPED) ou risco aceito formalmente.
- Escopo da B5 aprovado explicitamente pelo responsável.

## B5 — trading autônomo (em andamento, 2026-12-09)

Execução, ledger, risco e resiliência estão implementados e com evidência real
de Testnet; a suíte completa passou com 714 testes e 0 skipped. Permanecem
bloqueados: edge de mercado com dataset autorizado (B1), avaliação por
regime/timeframe e performance estatisticamente válida. A próxima fase (B6)
segue após a revisão humana da B5. Nenhum commit/push/deploy foi feito.

## B6 — início neural (2026-12-10)

Treinadores Transformer/LSTM/Ensemble, gates e registry ativos implementados;
artefatos sintéticos carregados pelo runtime. O próximo passo B6 exige dataset
OHLCV autorizado (B1), walk-forward multi-fold e calibração antes de qualquer
elegibilidade de produção. Nenhum commit/push/deploy foi feito.

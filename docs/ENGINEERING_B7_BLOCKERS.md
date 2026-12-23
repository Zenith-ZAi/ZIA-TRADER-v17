# ENGINEERING B7 — BLOCKERS

Data: 2026-12-11 · Sandbox Manus · sem commit/push/deploy.

## 1. Critério

Um item é bloqueador quando impede cumprir um requisito explícito da B7. Uma
limitação é um caminho deliberadamente não exercitado, documentado para não ser
confundido com aprovação. `SKIPPED` nunca é tratado como `PASSED`.

## 2. Bloqueadores abertos

| ID | Bloqueador | Tipo | Pré-requisito exato | Impacto | Estado |
| --- | --- | --- | --- | --- | --- |
| B6-model | Nenhum modelo real qualificado | Modelo/edge | Features e arquitetura com acurácia OOS ≥ 0,52 e retorno líquido positivo após custos, em walk-forward; treino no VPS/GPU | 0/6 na B6 e 0/3 no experimento B7; runtime segue sintético | **ABERTO** |
| B7-MAINNET | Mainnet desabilitada por política | Segurança | Autorização explícita, gate por usuário, armadura live, configuração de risco aprovada e revisão humana | Nenhuma ordem real; não é para “resolver” no Sandbox | **INTENCIONAL** |
| B7-KMS | KMS AWS não exercitado nesta execução | Credencial externa | `ZIA_AWS_KMS_KEY_ID` e credencial AWS válidas | 4 testes SKIPPED; código B3/B4 permanece coberto por testes condicionais | **NÃO EXERCITADO** |
| B7-TESTNET | Binance Testnet não exercitada nesta execução | Credencial externa | `BINANCE_TESTNET_KEY`/`SECRET` válidos | 4 testes SKIPPED; nenhuma ordem Testnet nova | **NÃO EXERCITADO** |
| B7-BROWSER | Sem E2E de navegador | Ferramenta | Playwright/Selenium + browser gerenciado | UI validada por HTTP/código, não por clique real | **LIMITAÇÃO** |
| B7-STRESS | Sem soak/stress/concorrência pesada | Escopo B7 | Janela dedicada, orçamento e monitoramento | Não aplicável ao Sandbox; fica para VPS | **FORA DE ESCOPO** |
| B7-REAL-FILLS | Sem fill parcial/cancelamento real nesta execução | Exchange | Testnet com eventos reais e repetição controlada | Cobertura unitária existente; não foi replicado como evento real | **LIMITAÇÃO** |
| B5-perf | Amostra econômica insuficiente | Evidência | Múltiplos ciclos/regimes com retornos persistidos | Nenhuma alegação de lucratividade; Adaptive Kelly desabilitado | **ABERTO** |

## 3. O que foi resolvido na B7

| Item | Resolução |
| --- | --- |
| Frontend ausente | Cliente estático em `web/` servido por `/ui`, com auth, dashboard, mercado, análise, ordem e logs |
| Feed sintético com candles inválidos | OHLCV válido, cadência por timeframe, seed 42 e reprodutibilidade |
| Venda manual sem caminho de saída | `submit_exit` manual autorizado sob flag/modo, pendência `kind=exit` e confirmação pelo mesmo `/order/confirm` |
| Contrato de rotas desatualizado | `tests/test_application_factory.py` inclui `/ui`, `/ui/` e `/ui/{path:path}` |
| Falta de evidência funcional | Smoke 25/25 e integridade de dados 3/3 |
| Regressão após mudanças | 726 passed, 8 skipped, 0 failed |

## 4. Dependências para o VPS

1. GPU e orçamento de treino para walk-forward multi-fold.
2. Credenciais KMS e Testnet configuradas fora do repositório, com rotação e
   auditoria.
3. Browser gerenciado para E2E, se o frontend for promovido além do escopo
   funcional.
4. Janela de soak/stress separada, com métricas de latência, memória e
   reconexão.
5. Estratégia de promoção de modelo que preserve os gates atuais.

## 5. Riscos que não devem ser mascarados

- O runtime ativo usa artefatos sintéticos; isso é aceitável para engenharia,
  mas não é evidência de edge.
- O smoke usa SQLite e exchange simulada; PostgreSQL e Redis reais são cobertos
  pela suíte, não pelo mesmo processo do smoke.
- O frontend não foi clicado por um browser automatizado.
- KMS e Testnet não foram reexecutados nesta sessão; os skips são honestos.
- Nenhum resultado desta fase autoriza live trading, Mainnet ou deploy.

## 6. Conclusão

Não há bloqueador crítico para a **validação funcional B7 no Sandbox**. Há um
bloqueador real de produto/modelo (B6-model), um bloqueio intencional de Mainnet
e lacunas externas documentadas. O projeto pode avançar para preparação do VPS,
mas não para produção.

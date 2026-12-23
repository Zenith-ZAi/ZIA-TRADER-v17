# ENGINEERING B10 — AUDITORIA FINAL DA INTEGRAÇÃO

Data: 2026-12-12 (UTC) · Ambiente: Manus Sandbox
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem financeira real.

## 1. Veredito executivo

A B10 encerra a trilha de consolidação B8–B10 com **PASSED em engenharia** e
**BLOCKED para produção financeira**. O código real do Core está integrado à API,
ao worker, ao `OrderManager`, ao avaliador G1–G12, ao `RiskAI`, ao ledger de
posições e ao registry de modelos. A aplicação sobe com a fábrica `create_app`,
o lifespan cria e encerra o runtime, as 65 rotas contratuais permanecem
disponíveis, o frontend estático é servido por `/ui` e o worker falha fechado
quando a configuração ou a reconciliação não é saudável.

A regressão completa terminou com **761 passed, 8 skipped, 0 failed**. A matriz
de aceite B10 executou **216 passed, 0 failed, 0 skipped** em 24,32 s. Os oito
skips são condicionais e exigem credenciais reais de AWS KMS ou Binance Testnet;
nenhum foi convertido em PASSED. O `pip check` não encontrou dependências
quebradas, o `alembic heads` e o `alembic current` no PostgreSQL apontam para
`b5a1c3e5f7d9 (head)` e o preflight VPS local passou em 12/12 verificações.

O bloqueio de produção não é um defeito de integração. Ele decorre de três
fatos verificáveis: **0/6 modelos neurais reais foram qualificados** na B6,
os artefatos ativos são sintéticos (`production_eligible=false`), e não houve
treino longo, soak, medição de latência/throughput em VPS provisionado,
backup/restore executado no VPS nem autorização para Mainnet. O sistema está
pronto para uma implantação VPS em **shadow/paper**, não para live.

## 2. Escopo auditado

| Área | Arquivos principais | Resultado |
| --- | --- | --- |
| Fábrica e ciclo de vida | `api/application.py`, `api/application_runtime.py`, `main.py` | `create_app` isola estado; runtime só nasce no lifespan; engines não iniciam sozinhas |
| Rotas e autenticação | `api/routers/*.py`, `api/dependencies.py`, `security/*` | 65 rotas/WS contratuais; identidade, sessões, CSRF, MFA e rate limit cobertos |
| Decisão e gates | `execution/trading_gates.py`, `execution/order_manager.py` | G1–G12 fail-closed em entrada, saída, confirmação e pré-envio |
| Core autônomo | `core/manager.py`, `core/engine.py`, `core/sniper_engine.py` | `market_context` leva voto, aprovação e versões; Sniper não contorna G4/G5 |
| Modelos | `learning/model_registry.py`, `core/model_voting.py`, `ai/ensemble_model.py` | Ativação exige métricas OOS; votação determinística; runtime sintético reprovado |
| Risco e contabilidade | `risk/risk_ai.py`, `execution/execution_engine.py`, `database_manager.py` | Risco, posições, taxas, idempotência, equity ledger e reconciliação testados |
| Frontend | `api/frontend.py`, `web/index.html`, `web/app.js`, `web/styles.css` | `/ui` com proteção de path traversal; token só em memória; sem storage de credencial |
| Worker | `worker.py` | Valida startup, exige PostgreSQL/Redis persistentes e reconciliação `ok` antes de engines |
| Operação | `scripts/vps_preflight.py`, `scripts/vps_backup.sh`, `docker-compose.vps.yml`, `deploy/` | Artefatos presentes; preflight local passou; nenhum deploy executado |
| Banco | `alembic/versions/*`, `alembic.ini` | Head única `b5a1c3e5f7d9`; upgrade/downgrade/upgrade cobertos |

## 3. Fluxo integrado observado

O caminho manual começa em `POST /order`, exige `get_trader_user`, rejeita
`source` diferente de `manual`, remove `confirmed` do corpo e entrega a ordem ao
`OrderManager.submit` com o proprietário autenticado. O `OrderManager`
autoriza a fonte, canonicaliza o símbolo, obtém cotação quando o preço não veio
no payload, normaliza step/tick/minNotional, detecta saída manual, consulta
saldo e risco e chama `TradingGateEvaluator.evaluate_entry`. A ordem só vira
pendência ou execução se o relatório G1–G12 permitir. A confirmação revalida
saldo, risco, circuito, reconciliação e propriedade do token; o envio final
passa por `evaluate_pre_send`, que repete as verificações críticas.

O caminho autônomo nasce no `RoboTraderUnified`. O motor monta o voto com
`aggregate_model_votes`, anexa `approval`, `approved`, `model_versions` e
`model_states` ao `market_context`, e o `OrderManager` aplica G4/G5. O
`SniperEngine` envia explicitamente voto ausente ou não aprovado, de modo que
o bypass de IA é bloqueado pelos mesmos gates. O `ExecutionEngine` persiste a
intenção, executa no adapter selecionado, registra fill, atualiza posição e
ledger e mantém a reconciliação como condição de G12.

A saída segue um caminho próprio: `submit_exit` exige posição persistida,
recusa quantidade acima da posição, revalida risco de saída e chama
`evaluate_exit`; G4/G5 são marcados como não aplicáveis à redução, mas G10 e
G12 continuam obrigatórios. A venda manual sem posição retorna HOLD/bloqueio,
não abre short spot.

## 4. Startup, configuração e flags

O lifespan de `api/application.py` chama `validate_startup_configuration` antes
de criar o runtime. A validação recusa `TENANT_MODE` diferente de `single`,
autostart live sem autorização/armadura e qualquer configuração de produção
insegura. Em produção/staging, `production_configuration_errors` exige
`SECRET_KEY` com pelo menos 32 bytes e sem placeholder, desliga autenticação
demo, exige `AUTH_MODE` `env` ou `database`, exige cookies seguros e cofre AWS
KMS no modo database, exige PostgreSQL, Redis, Alembic head e rate limit Redis,
e recusa `BINANCE_MODE` live/mainnet.

As flags efetivas observadas no Sandbox foram:

| Flag | Valor | Efeito |
| --- | --- | --- |
| `ENVIRONMENT` | `development` | Validações de produção não são aplicadas por padrão |
| `AUTH_MODE` | `demo` | Adequado apenas ao Sandbox; produção exige `env` ou `database` |
| `DEMO_AUTH_ENABLED` | `False` | Login demo desabilitado no processo auditado |
| `BINANCE_MODE` | `simulated` | Nenhuma ordem real é despachada |
| `LIVE_TRADING_ENABLED` | `False` | Execução live desligada |
| `LIVE_MODE` | `False` | Live mode desligado |
| `LIVE_KILL_SWITCH` | `True` | Kill switch ativo |
| `SHADOW_MODE_ENABLED` | `True` | Shadow/paper preservado |
| `AUTONOMOUS_TRADING_ENABLED` | `False` | Autonomia desligada por padrão |
| `NEURAL_MODELS_ENABLED` | `False` | Inferência neural desligada por padrão |
| `MANUAL_TRADING_ENABLED` | `False` | Ordem manual desligada por padrão |
| `AUTO_START_ENGINES` | `False` | Nenhum motor inicia no boot |
| `ORDER_MANAGER_MODE` | `manual` | Caminho manual, sem autonomia |
| `TENANT_MODE` | `single` | Contrato single-tenant explícito |

O valor de `SECRET_KEY` não foi impresso. O comprimento observado foi 18 bytes,
o que é aceitável apenas em desenvolvimento; a validação de produção reprova
esse valor por comprimento e por marcador de placeholder.

## 5. Banco, migrações e integridade

O PostgreSQL 16 local `zia_test` está na head `b5a1c3e5f7d9`. O teste
`test_initial_migration_upgrade_downgrade_upgrade_postgresql` executa o ciclo
completo, e `test_initial_migration_upgrade_downgrade_upgrade_sqlite` cobre o
fallback. O equity ledger é append-only, idempotente por chave de evento,
escopado por conta e protegido contra mutação em PostgreSQL; a migração recusa
adotar tabela pré-existente e bloqueia UPDATE/DELETE/downgrade com evidência.

A contabilidade de posição foi exercitada por 21 testes: preço médio ponderado,
saída parcial, taxas, fill duplicado idempotente, rejeição de oversell, déficit
de exchange, sobrevivência a restart, captura de ledger desligada por padrão,
precisão NUMERIC, escrita concorrente e ordenação limitada de leituras. Não há
alegação de lucratividade; a amostra econômica continua insuficiente.

## 6. Frontend, API e worker

O frontend é servido por `api/frontend.py` com `WEB_ROOT` resolvido e
`relative_to(WEB_ROOT)` antes de qualquer leitura; tentativas de path traversal
retornam 404. `index.html` declara o modo seguro (`LIVE=false`, `KILL=true`,
`SHADOW=true`, `NEURAL=false`), o login usa o endpoint de token e o token fica
somente em memória. Não há `localStorage` nem `sessionStorage` para credenciais.
O dashboard consulta status, mercado, análise, logs, posições e ordem manual.

O worker valida a configuração antes de abrir o banco, recusa SQLite quando
`REQUIRE_PERSISTENT_DATABASE=true`, exige Redis persistente quando configurado,
conecta o exchange, executa reconciliação e só inicia motores se
`AUTO_START_ENGINES=true` **e** a reconciliação estiver explicitamente `ok`.
Com `AUTO_START_ENGINES=false`, o worker apenas verifica a infraestrutura e
encerra; esse é o comportamento esperado no Sandbox.

## 7. Achados e severidade

| ID | Achado | Severidade | Situação |
| --- | --- | --- | --- |
| B10-F1 | Nenhum modelo real `production_eligible` (0/6) | **Alta para produção** | Bloqueio mantido; runtime sintético; sem promoção |
| B10-F2 | G2 aceita preço manual positivo sem timestamp quando não há `data_quality` | Média | Documentado como compatibilidade transitória; ordens manuais de teste |
| B10-F3 | Multi-tenant não implementado | Média | Recusado por configuração; produto é single-tenant |
| B10-F4 | KMS/Binance Testnet reais não exercitados nesta execução | Média | 8 skips condicionais; exigem credenciais |
| B10-F5 | Sem medição de latência, throughput, soak ou backup/restore em VPS | Média | Fora do escopo autorizado; próximo passo operacional |
| B10-F6 | `AUTH_MODE=demo` é o default de desenvolvimento | Baixa | Produção reprova demo; `.env.vps.example` exige modo seguro |

Nenhum achado crítico de injeção, bypass de gate, vazamento de segredo,
path traversal ou execução live foi encontrado. A varredura de segredos
encontrou 13 ocorrências, todas fixtures de teste ou senhas de teste; nenhuma
credencial real, chave privada ou `AKIA...` foi localizada.

## 8. Veredito B10

**B10 engenharia: PASSED.** A integração completa, a segurança configurável,
a contabilidade, a recuperação e o frontend/API foram auditados e testados com
código real no Sandbox. **Produção: BLOCKED** até que exista modelo real
qualificado, VPS provisionado, soak/latência/throughput medidos, backup/restore
ensaiado e autorização explícita para live. Nenhum commit, push, deploy,
Mainnet ou ordem real foi executado nesta fase.

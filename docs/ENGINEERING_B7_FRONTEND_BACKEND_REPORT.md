# ENGINEERING B7 — FRONTEND / BACKEND REPORT

Data: 2026-12-11 · Sandbox Manus · sem commit/push/deploy.

## 1. Estado herdado

A auditoria B7 confirmou que o repositório **não possuía frontend**: não havia
`package.json`, Vite, Next.js nem HTML de aplicação. Existiam apenas o backend
FastAPI, o WebSocket de dashboard e contratos de autenticação. Criar uma SPA com
novas dependências seria desproporcional para o escopo de validação funcional e
aumentaria o risco de duplicar contratos.

A decisão foi reutilizar a aplicação FastAPI como origem do cliente e manter um
único backend autoritativo. O frontend não calcula risco, não decide ordem e não
substitui o OrderManager; ele apenas apresenta estado e envia comandos que o
backend valida.

## 2. Arquitetura adotada

```
Navegador
  └── GET /ui, /ui/styles.css, /ui/app.js  → FastAPI FileResponse
  └── POST /token                          → JWT
  └── GET /status, /market, /logs          → backend autoritativo
  └── POST /core/analyze                   → motor real
  └── POST /order                          → pendência
  └── POST /order/confirm                  → execução simulada
```

Não há proxy separado, servidor Node ou build step. O frontend é estático e
consome os mesmos contratos usados pelos testes de API.

## 3. Arquivos e responsabilidades

| Arquivo | Responsabilidade |
| --- | --- |
| `web/index.html` | Estrutura: login, dashboard, posições, mercado, análise, ordem manual, confirmação, logs e estados de carregamento/erro |
| `web/styles.css` | Layout responsivo simples, sem dependência externa |
| `web/app.js` | Login, token em memória, polling de 5 s, chamadas de API, renderização e confirmação de ordem |
| `api/frontend.py` | Router `/ui`, `FileResponse`, validação de caminho e `Cache-Control: no-store` |
| `api/application.py` | Inclusão do router de frontend na app factory |
| `tests/test_b7_frontend_api.py` | Contrato HTML/CSS/JS, traversal, login/status/logs e ausência de storage |
| `tests/test_application_factory.py` | Lista exata de rotas, agora incluindo `/ui` |

## 4. Contrato de rotas

| Rota | Resultado |
| --- | --- |
| `GET /ui` | `index.html`, `200`, `text/html` |
| `GET /ui/` | `index.html`, `200` |
| `GET /ui/{path:path}` | Asset existente; caminho inexistente ou traversal bloqueado |
| `GET /healthz` | Saúde do runtime e gates |
| `POST /token` | Login e emissão de token |
| `GET /status` | Saldo, posições e estado do motor |
| `GET /market` | Candles/mercado conforme provider |
| `POST /core/analyze` | Sinal, confiança e qualidade de dados |
| `GET /logs` | Eventos de auditoria |
| `POST /order` | Cria pendência ou rejeita ordem inválida |
| `POST /order/confirm` | Confirma pendência e executa no adapter |

O teste de contrato exato em `tests/test_application_factory.py` evita que uma
rota nova apareça ou desapareça silenciosamente.

## 5. Segurança do frontend

- O token é guardado apenas em uma variável JavaScript em memória.
- Não há `localStorage`, `sessionStorage`, cookie persistente ou token em URL.
- O WebSocket não é usado com token em query string; o polling usa o header
  `Authorization: Bearer`.
- O backend continua sendo a autoridade: esconder um botão não autoriza nada.
- A ordem manual exige confirmação explícita antes de `/order/confirm`.
- O `FileResponse` resolve o caminho e recusa traversal; o teste cobre
  `../` e caminhos fora de `web/`.
- `Cache-Control: no-store` evita cache de página autenticada.

## 6. Funcionalidades da interface

1. **Login**: formulário de usuário/senha, erro visível, botão de saída.
2. **Dashboard**: status, saldo, modo de trading, flags e posições abertas.
3. **Posições**: símbolo, quantidade, preço de entrada e P&L quando disponível.
4. **Mercado**: último preço/candles retornados por `/market`.
5. **Análise**: ação, confiança, status e qualidade dos dados de `/core/analyze`.
6. **Ordem manual**: símbolo, lado, quantidade, preço e confirmação.
7. **Confirmação**: mostra o resumo antes de enviar `/order/confirm`.
8. **Logs**: consulta autenticada e exibição de eventos.
9. **Estados**: loading, erro de API, sessão expirada e atualização periódica.

O polling ocorre a cada 5 s. Não foi adotado streaming contínuo para manter a
validação determinística e evitar dependência de um browser real.

## 7. Testes executados

| Teste | Cobertura | Resultado |
| --- | --- | --- |
| `test_ui_serves_html_css_js` | Conteúdo e tipos dos três assets | PASSED |
| `test_ui_blocks_path_traversal` | Tentativas de sair de `web/` | PASSED |
| `test_ui_login_status_logs_contract` | Login, status autenticado e logs | PASSED |
| `test_frontend_has_no_persistent_storage` | Ausência de localStorage/sessionStorage | PASSED |
| Smoke `frontend_index_served` | `/ui` no runtime real | PASSED, 11,43 ms |
| Smoke `frontend_asset_served` | Asset no runtime real | PASSED, 4,00 ms |
| Smoke `status_requires_authentication` | 401 sem token | PASSED |
| Smoke `frontend_login_contract` | Login no runtime | PASSED |

## 8. Limitações

- Não há teste E2E de navegador: Playwright/Selenium não estão instalados e a
  B7 não exigiu adicionar essa dependência.
- O layout foi validado por contrato HTTP e inspeção de código, não por
  screenshots ou testes de acessibilidade.
- O frontend cobre o caminho funcional principal; não implementa todos os
  recursos administrativos de B4 (MFA, gestão de credenciais, live arm).
- O WebSocket `/ws/dashboard` continua disponível no backend, mas a UI usa
  polling por simplicidade e para evitar token em URL.

## 9. Veredito

**Frontend/backend: PASSED para o escopo funcional B7.** A UI comunica-se com
os contratos reais, autentica, exibe estado, executa análise e participa do
fluxo de ordem com confirmação. A ausência de browser E2E é uma limitação
documentada, não um bloqueio crítico do Sandbox.

# ENGINEERING B10 — AUDITORIA DE SEGURANÇA

Data: 2026-12-12 (UTC) · HEAD `649a763` · Sem commit, push, deploy ou Mainnet.

## 1. Escopo e método

A auditoria cobriu autenticação, sessões, CSRF, MFA, rate limit, CORS,
middleware de correlação, tratamento de erros, varredura de segredos, validação
de startup, cofre de credenciais, kill switch, autorização live, proteção de
arquivos estáticos e o caminho de auditoria dos gates. O método combinou leitura
do código, execução da suíte de segurança e varredura textual do repositório,
sem acessar credenciais reais ou enviar ordens.

## 2. Resultado executivo

A suíte de segurança e startup executou **46 passed, 0 failed**. Ela reúne
`tests/test_security_audit.py`, `tests/test_p1_observability.py`,
`tests/test_control_plane_safety.py`, `tests/test_settings_secrets.py` e
`tests/test_startup_validation.py`. A matriz B10 acrescentou 24 testes de
autenticação/sessão/WebSocket, 24 de observabilidade/kill switch e 8 de
frontend/API. Nenhum bypass de gate, injeção, vazamento de segredo, path
traversal ou execução live foi reproduzido.

A varredura de segredos encontrou **13 correspondências**, todas em fixtures de
teste ou scripts de sandbox: `secret-1234567890`, `testnet-secret-123456`,
`N3w-Str0ng-Passw0rd!` e similares. Não foi encontrada chave privada PEM,
credencial `AKIA...`, token de produção ou senha real. O `.env` real não está
versionado; existem apenas `.env.example` e `.env.vps.example`.

## 3. Autenticação e sessões

O modo de autenticação é selecionável por configuração. `AUTH_MODE=demo` é
adequado somente ao Sandbox e é recusado em produção/staging quando
`DEMO_AUTH_ENABLED=true`. O modo `env` exige usuário e senha com pelo menos
16 bytes e sem placeholder. O modo `database` exige cookies seguros,
`SameSite` `lax` ou `strict`, registro público desativado, tempos de access e
refresh dentro de faixas seguras, reset sem retorno de token e cofre AWS KMS
com `EXCHANGE_CREDENTIAL_SOURCE=vault`.

As sessões são server-side, com access JWT curto, refresh opaco rotativo,
detecção de reuso e CSRF double-submit. Os testes
`test_refresh_requires_csrf_and_rotates` e os testes de identidade B4 cobrem
login, logout, refresh, troca de senha, MFA, bloqueio e revogação. O WebSocket
aceita credencial somente no header `Authorization: Bearer`; `?token=` é
recusado por padrão e só é permitido com `WS_ALLOW_QUERY_TOKEN=true`, uma
exceção de transição documentada.

## 4. Rate limit e CORS

O `RequestRateLimitMiddleware` aplica limite por IP/usuário. Em produção, o
backend precisa ser Redis (`RATE_LIMIT_BACKEND=redis`) com URL `redis://` ou
`rediss://`; o fallback local é aceitável apenas em desenvolvimento. A chave é
derivada por SHA-256 e o `X-Forwarded-For` só é confiado quando há proxy
confiável configurado. A suíte B4-RL cobre janela atômica, fallback auditável e
recusa de cabeçalho não confiável.

O CORS usa uma lista explícita de origens (`CORS_ALLOWED_ORIGINS`), métodos
`GET`, `POST` e `OPTIONS`, headers `Authorization` e `Content-Type`, e
`allow_credentials` controlado por configuração (default `false`). Não há
wildcard `*` com credenciais.

## 5. Segredos e configuração

`Settings` oculta campos sensíveis em `repr` e `model_dump`; os testes
`test_sensitive_settings_are_hidden_from_repr_and_model_dump` e
`test_settings_uses_environment_then_dotenv_then_opt_in_secret_file` validam o
comportamento. O carregamento de arquivo de segredo é opt-in e não tem mount
padrão. A validação de startup é fail-closed: em produção/staging ela recusa
`SECRET_KEY` curto ou placeholder, autenticação demo, senha fraca, flags de
execução ligadas, ausência de PostgreSQL/Redis persistentes, ausência de
Alembic head, rate limit não-Redis e `BINANCE_MODE` live/mainnet.

Os testes de rejeição cobrem `SECRET_KEY`, `AUTH_PASSWORD`,
`LIVE_TRADING_ENABLED`, `AUTO_START_ENGINES`, `REQUIRE_PERSISTENT_DATABASE` e
`BINANCE_MODE`. O teste
`test_validator_error_never_contains_secret_values` confirma que mensagens de
erro não ecoam o valor sensível.

## 6. Kill switch e autorização live

O kill switch é global e por conta. O `ExecutionEngine` verifica o estado antes
e depois da normalização, e o `OrderManager` reaplica G11 em entrada, saída,
confirmação e pré-envio. A suíte `test_control_plane_safety.py` cobre a matriz
de flags live, bloqueio de dispatch para `place_order`,
`place_protection_order` e `place_oco_orders`, latch local, shadow, restart sem
auto-rearm, emergência global/por usuário e ausência de conector configurado.

O modo live exige autorização explícita por usuário, armadura durável com TTL,
`LIVE_RISK_CONFIG_APPROVED`, `risk_guard` e flags coerentes. Nenhum caminho
alternativo permite live com `LIVE_MODE=false`, `LIVE_TRADING_ENABLED=false` ou
`LIVE_KILL_SWITCH=true`. Nesta execução, todas as flags permaneceram seguras e
nenhuma ordem real foi enviada.

## 7. Superfície HTTP e arquivos estáticos

A fábrica registra 65 rotas/WS contratuais, verificadas por
`test_app_factory_has_isolated_state_and_preserves_route_contract`. Rotas
sensíveis (`/order`, `/order/confirm`, `/admin/kill-switch`, `/auth/*`,
`/exchange-credentials/*`, `/admin/live/*`) exigem dependências de trader ou
admin. O endpoint `/order` não aceita `source` de IA e remove `confirmed` do
corpo, impedindo que o cliente pule a confirmação.

O frontend é servido por `FileResponse` a partir de `WEB_ROOT` resolvido. Cada
caminho é validado com `relative_to(WEB_ROOT)` e `is_file()`; tentativas de
`../` retornam 404. As respostas usam `Cache-Control: no-store`. O JavaScript
não persiste token em `localStorage` ou `sessionStorage`.

## 8. Auditoria dos gates

O `TradingGateEvaluator` grava um `SystemLog` por avaliação, com componente
`TradingGates`. O relatório é imutável e inclui `gate_report` em todas as
respostas de rejeição e de pendência. O teste de falha de auditoria
(`test_audit_failure_fails_closed`) força erro de escrita e confirma
que G12 bloqueia a execução em vez de permitir sem registro. O correlation ID é
propagado sem expor `Authorization`, conforme
`test_correlation_id_is_propagated_without_exposing_authorization`.

## 9. Achados

| ID | Achado | Severidade | Tratamento |
| --- | --- | --- | --- |
| B10-S1 | `AUTH_MODE=demo` é default de desenvolvimento | Baixa | Produção reprova demo; VPS deve usar `env` ou `database` |
| B10-S2 | `SECRET_KEY` default tem 18 bytes | Baixa | Aceitável só em desenvolvimento; produção exige ≥32 bytes |
| B10-S3 | KMS/Binance Testnet reais não exercitados nesta execução | Média | 8 skips condicionais; credenciais não estavam no ambiente |
| B10-S4 | Sem varredura dinâmica de dependências/SAST externo nesta fase | Baixa | `pip check` limpo; análise estática própria passou |
| B10-S5 | Sem TLS local no Sandbox | Baixa | VPS deve usar Nginx/TLS e `REQUIRE_TLS_PROXY=true` |

Não há achado crítico ou alto aberto de segurança de código. O risco residual
principal é operacional: a VPS ainda não foi provisionada nem submetida a
hardening, TLS real, backup/restore e monitoramento contínuo.

## 10. Veredito

**Segurança de engenharia: PASSED.** **Segurança de produção: BLOCKED** até
hardening da VPS, credenciais reais no cofre, TLS, backup/restore ensaiado e
autorização explícita para live. Nenhum segredo real foi encontrado, nenhum
skip foi convertido em PASSED e nenhuma ordem real foi executada.

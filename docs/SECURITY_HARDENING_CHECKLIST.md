# ZIA-TRADER-v17 — Checklist de Hardening de Segurança (B18)

Legenda: **[x]** implementado e com evidência no Sandbox; **[v]** preparado no repositório e pendente de validação no VPS; **[b]** bloqueado/depende de terceiros.

## A. Linux / VPS

| # | Item | Estado | Evidência / comando |
|---|---|---|---|
| A1 | SSH só por chave; `PermitRootLogin no`; `PasswordAuthentication no` | [v] | `/etc/ssh/sshd_config.d/99-zia.conf`, `sshd -t` |
| A2 | Usuário de deploy sem login root cotidiano | [v] | `useradd -m -s /bin/bash deploy` |
| A3 | Firewall default-deny inbound; só 22 (faixa confiável) e 443 | [v] | `scripts/firewall_setup.sh`, `scripts/setup_firewall.sh`, `sudo ufw status verbose` |
| A4 | Portas 8000, 5432, 6379 e 9090 nunca abertas | [x]/[v] | Compose: DB/Redis sem `ports`; API só `127.0.0.1:${API_HOST_PORT}` (`compose_structure_redacted.json`); Prometheus `127.0.0.1:9090`. Verificar com `ss -lntp` no VPS |
| A5 | Atualizações automáticas de segurança | [v] | `unattended-upgrades` habilitado |
| A6 | Disco cifrado, acesso físico controlado | [v] | provedor |
| A7 | `fail2ban` opcional para SSH | [v] | `fail2ban-client status sshd` |
| A8 | Docker daemon: sem API TCP, socket só root/docker | [v] | `/etc/docker/daemon.json`, `docker info` |

## B. TLS / proxy reverso

| # | Item | Estado | Evidência |
|---|---|---|---|
| B1 | HTTPS obrigatório, HTTP→301 | [v] | `deploy/nginx.conf`; teste `test_vps_tls_preflight.py` |
| B2 | TLS 1.2/1.3, ciphers fortes, HSTS | [v] | `deploy/nginx.conf`; `openssl s_client` no VPS |
| B3 | CSP, `X-Content-Type-Options`, `Referrer-Policy`, `server_tokens off` | [x] | `deploy/nginx.conf` |
| B4 | Chave privada montada só no nginx | [x] | `test_vps_compose_passes_tls_probe_settings_without_mounting_private_key_in_api` |
| B5 | `/metrics`, `/docs`, `/redoc`, `/openapi.json` bloqueados no proxy | [x] | `location /metrics { deny all; return 404; }` |
| B6 | Allowlist de rotas da API no proxy; WebSocket `/ws/` com upgrade | [x] | `deploy/nginx.conf` |
| B7 | Renovação de certificado e alerta de expiração | [v] | certbot + alerta `probe_ssl_earliest_cert_expiry` |

## C. Aplicação

| # | Item | Estado | Evidência |
|---|---|---|---|
| C1 | JWT HS256 exclusivo, `exp`/`iat` obrigatórios, `iat` futuro rejeitado, `alg=none` recusado | [x] | `security/jwt_utils.py`, `test_b18_infrastructure_security.py` |
| C2 | `SECRET_KEY` ≥32 bytes, sem placeholder | [x] | `config/startup_validation.py`, `test_startup_validation.py` |
| C3 | `METRICS_TOKEN` ≥32 bytes obrigatório em staging/produção; `/metrics` 401 sem Bearer | [x] | `api/routers/health.py`, `test_b18_metrics_endpoint_requires_bearer_token_when_configured`; scrape Prometheus com `credentials_file` |
| C4 | CORS sem wildcard, sem credentials em produção | [x] | `production_configuration_errors` |
| C5 | RBAC, isolamento por usuário, WebSocket autenticado (sem token em query) | [x] | testes B4 `test_b4_identity`, `test_websocket_auth`, `test_control_plane_safety` |
| C6 | Rate limit distribuído Redis obrigatório em VPS | [x] | `test_b4_distributed_rate_limit` |
| C7 | SQL via ORM/parametrização; sem SQL concatenado com input | [x] | `scripts/security_audit.py`, `test_b4_security_static` |
| C8 | Fail closed em auth/authz/DB/Redis/cofre | [x] | `test_final_safety_gates`, `test_default_safety_flags` |
| C9 | MFA admin (TOTP) disponível | [x] | `/auth/mfa/*` (B4) |
| C10 | MFA obrigatório para todos os admins | [v] | recomendação: ativar no staging |
| C11 | Flags live/mainnet/autostart/autônomo/manual/neural false; kill switch e shadow true | [x] | `test_startup_validation.py`, smoke real: `/readyz` com `live_trading_enabled=false`, `live_kill_switch=true` |

## D. Segredos e credenciais

| # | Item | Estado | Evidência |
|---|---|---|---|
| D1 | Sem segredos no Git; `.env*` e `deploy/secrets/*` ignorados | [x] | `.gitignore`; job CI `secrets` (gitleaks 8.30.1) |
| D2 | Credenciais de exchange só do cofre aws-kms em staging/produção | [x] | `CREDENTIAL_VAULT_BACKEND=aws-kms` exigido no startup |
| D3 | Sem fallback plaintext quando o cofre/KMS falha | [x] | `UnavailableExchangeCredentialVault` |
| D4 | Logs redigem credenciais, tokens, JWT, chaves AWS e query strings sensíveis | [x] | `sanitize_log_value`, `test_b18_logs_redact_nested_credentials_and_signatures` |
| D5 | Chaves de exchange separadas por usuário; staging/Testnet ≠ produção | [x] | B4 ownership; Compose `BINANCE_*` vazios |
| D6 | Rotação de credenciais de exchange e de `SECRET_KEY` | [x] fluxo / [v] operação | `PUT /exchange-credentials/{id}/secret`; rotação de `SECRET_KEY` invalida sessões |
| D7 | **Saque desativado nas chaves Binance Testnet/produção** | [b] | Não comprovado: exige verificação no painel Binance com as chaves reais. Sem credenciais novas geradas |
| D8 | IAM KMS de menor privilégio | [v] | policy com `kms:Encrypt/Decrypt/GenerateDataKey` só na chave do cofre |
| D9 | Retenção: `.dump` 14 dias padrão; logs/artigos com retenção definida | [v] | `BACKUP_RETENTION_DAYS`, `ORDER_BOOK_HISTORY_RETENTION_DAYS` |

## E. Containers e dependências

| # | Item | Estado | Evidência |
|---|---|---|---|
| E1 | Bases por digest multiarquitetura | [x] | Dockerfile, Compose |
| E2 | Non-root (uid 999) em backend e frontend | [x] | smoke real: `uid 999`, `Config.User=nonroot:nonroot` |
| E3 | `read_only`, `cap_drop ALL`, `no-new-privileges` | [x] | smoke real: `ReadonlyRootfs=true`, `CapDrop=[ALL]` |
| E4 | DB e Redis sem portas publicadas, em rede interna | [x] | `test_b18_compose_has_no_public_database_redis_or_mutable_base_images` |
| E5 | pip-audit no lock runtime e nos pacotes instalados na imagem | [x] 0/0 | `dependency_audit_after.json`, `image_dependency_audit.json` |
| E6 | Lock de desenvolvimento separado e auditado | [x] | `requirements-dev.lock`, job `audit` |
| E7 | CI com actions pinadas por SHA, `contents: read`, sem deploy | [x] | `.github/workflows/ci.yml` |
| E8 | Capacidades mínimas do container DB validado em runtime | [v] | bloqueado no Sandbox (Compose up indisponível) |

## F. Monitoramento

| # | Item | Estado | Evidência |
|---|---|---|---|
| F1 | `/livez` sem IO; `/readyz` e `/healthz` reais | [x] | smoke real 200 com PostgreSQL e Redis reais |
| F2 | Alertas de reconciliação, kill switch, drawdown, heartbeat do worker, exchange, dados stale, readiness | [x] | `deploy/alert_rules.yml` (9 regras) |
| F3 | Destino de notificação de alertas (e-mail/Slack/PagerDuty) | [v] | configurar no staging |
| F4 | Centralização de logs sem segredos | [v] | logs JSON com `correlation_id` |

## G. Atualização B19 (runtime)

- [x] `cap_drop: ALL` com capacidades mínimas por serviço validadas em runtime (db, redis com DAC_OVERRIDE para o AOF, nginx)
- [x] nginx e frontend read-only com tmpfs para cache/pid; TLS root:root 0600
- [x] API com bind configurável (`API_HOST`) e publicada apenas em loopback no VPS
- [x] Allowlist do proxy cobre as rotas reais do frontend (`/users/me`, `/auth/logout` incluídos)
- [x] `/metrics`, `/docs`, `/redoc`, `/openapi.json` → 404 no proxy; WS sem auth fechado
- [x] Falha fechada sem Redis/PostgreSQL (503 no readyz, worker não sobe)
- [x] Rollback por digest provado localmente
- [x] pip-audit do lock dev: 0 vulnerabilidades (Playwright 1.66.1, versão atual)
- [ ] Saque desativado em chave Mainnet (BLOCKED — só no painel da Binance)
- [ ] TLS/firewall/UFW reais no VPS (BLOCKED)

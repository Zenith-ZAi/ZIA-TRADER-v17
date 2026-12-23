# B19 — Continuidade (escopo aprovado pelo usuário: Compose completo + fechamento pré-VPS)

Início 2026-12-22 ~19:52Z. Usuário: "Siga com o escopo recomendado (Compose completo + fechamento pré-VPS)". Anexo "B19-Fase.txt" era idêntico ao prompt B18 (sha 239ff5ea…537a) — B18 já concluída.

Escopo B19: (1) validar Compose completo (redes internas, proxy TLS, frontend, PG/Redis containers, capacidades DB); (2) rollback de imagem por digest; (3) prova de permissões das credenciais Testnet; (4) revisão advisories dev (Playwright). Itens dependentes de VPS = bloqueio documentado. Sem commit/push/deploy.

## Achados reais de runtime (Sandbox)
- Daemon: bridge impossível (kernel sem tabela `iptables raw`): `docker network create` funciona, endpoint falha "Unable to enable DIRECT ACCESS FILTERING". Não remediar sem autorização.
- Criado `docker-compose.sandbox-hostnet.yml` (SOMENTE Sandbox, network_mode host, ports altas: db 15432, redis 16379, api 8000, frontend 8080, nginx 18080/18443; `networks: !reset []`). Anchors YAML merge não processam !reset → usar linhas explícitas.
- `deploy/nginx.sandbox-hostnet.conf` e `deploy/frontend-nginx.sandbox-hostnet.conf` (mesmas regras, loopback).
- `docker-compose.yml` ganhou serviço nginx (profile proxy, nginx:1.27-alpine digest, TLS_DIR deploy/tls, edge+edge_public).
- BUG REAL: tmpfs na forma lista `/tmp:size=…,mode=…` era inválido → "invalid mount path: mode=1777". Corrigido para `- "/tmp:size=..."` nos dois compose.
- BUG REAL: redis oficial com cap_drop ALL falha (entrypoint chown /data + setpriv → redis uid999). Fix: cap_add [CHOWN, SETUID, SETGID] (ambos compose). db ok com [CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID]; db-init migrou todas migrations em PG container real.
- BUG REAL: nginx proxy read_only falhava (mkdir /var/cache/nginx; chown worker). Fix: tmpfs /var/cache/nginx e /var/run + cap_add [CHOWN, SETUID, SETGID]. Também TLS files devem ser root:root 600 (master root sem DAC_OVERRIDE não lê arquivo de outro uid) — documentar no runbook.
- Teste B18 atualizado: cap_add permitido p/ db, redis, nginx.

## Probes OK (docs/evidence/b19/stack_probes.log, compose_up_hostnet.log)
HTTP 18080→301 https; HTTPS /livez 200 com HSTS/X-Frame/CSP/nosniff/Referrer; TLS CN=localhost; /readyz 200 database/redis persistent=true; /metrics /docs /redoc /openapi.json → 404 no proxy; POST /order sem auth 401; frontend / 200 (title ZIA Trader — Sandbox), /app.js 200; worker heartbeat healthy trading_started false; api gates live_trading_enabled false, kill_switch true, engines {}; todos serviços healthy (nginx starting→healthy).
- Nota: em dev a API escuta 0.0.0.0:8000 (host-net). No VPS Compose publica só 127.0.0.1:${API_HOST_PORT}. Verificar se há API_HOST setting; se não, documentar (nginx é único ponto público).
- /trading/start POST via proxy → 405 nginx (rota fora da allowlist do nginx: location regex não inclui trading/sniper) — verificar se frontend usa; candidato a allowlist.

## Pendente
Rollback por digest (compose APP_IMAGE + docker run); permissões Testnet (cofre local B15? checar .engineering/import_b4_credentials.py sem imprimir segredos; Binance apiRestrictions enableWithdrawals); pip-audit requirements-dev.lock + upgrade Playwright; testes focados (b18 infra, vps, startup), regressão completa; docs B19 report/runbook/checklist updates; tracker/state/continuity; `compose down` limpeza do projeto zia-b19 (manter volumes? remover).

## Fechamento (2026-12-22 ~20:12Z)
Tudo acima foi concluído: restart/persistência (fix DAC_OVERRIDE redis), rollback por digest (b18 ea8a7eee → b19 bfa977be → b18), Testnet read-only (canWithdraw=true, saldo fictício; Mainnet BLOCKED), pip-audit dev 0 vuln, suíte 925 passed, Compose config staging/produção OK, docs B19/runbook/checklist/tracker/state atualizados. Stack zia-b19 parado sem `-v` (volumes zia-b19_* mantidos). Build exige `sudo docker build --network=host` no Sandbox.

# B19 — Validação do Compose completo e fechamento pré-VPS

Data: 2026-12-22 · Sessão: Sandbox Manus (`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9`) · Escopo aprovado pelo usuário: "Siga com o escopo recomendado (Compose completo + fechamento pré-VPS)".

O anexo `B19-Fase.txt` enviado pelo usuário é idêntico, byte a byte (sha256 `239ff5ea…537a`), ao prompt da B18, que já foi concluída e evidenciada. Por isso a B19 seguiu o escopo recomendado na B18.8: subir o Compose completo com redes, proxy TLS, frontend, PostgreSQL e Redis em containers, provar o rollback de imagem por digest, checar as permissões das credenciais Testnet e revisar os advisories das dependências de desenvolvimento. Produção e trading real continuam desativados. Nada foi commitado, enviado ao GitHub ou deployado. HEAD continua em `649a763bd8b4c92953850e6cc34e04c7e94fc566`.

## 1. Ambiente e limitação do daemon

O kernel do Sandbox não tem a tabela `iptables raw`. Com isso o daemon cria redes bridge, mas falha ao ligar containers a elas: `Unable to enable DIRECT ACCESS FILTERING … table raw: Table does not exist`. Esse defeito não foi contornado mexendo no kernel, porque isso exigiria privilégio e mudaria o host. Para validar o stack de verdade, criei `docker-compose.sandbox-hostnet.yml`, que é exclusivo do Sandbox e não é usado no VPS. Ele sobrepõe os serviços para `network_mode: host`, move as portas para faixas que não colidem com o host (PostgreSQL 15432, Redis 16379, API 8000, frontend 8080, nginx 18080/18443) e faz o PostgreSQL e o Redis escutarem apenas em loopback. As regras de segurança do nginx continuam sendo as mesmas da produção, e o diff contra `deploy/nginx.conf` e `deploy/frontend-nginx.conf` foi verificado ("SAME_RULES"). O `docker-compose.yml` do Sandbox ganhou o serviço `nginx` (profile `proxy`), com a mesma imagem e configuração do VPS.

## 2. Defeitos reais encontrados pelo runtime e correções

A subida do stack encontrou problemas que só aparecem com containers reais. Todos foram corrigidos nos dois Compose (Sandbox e VPS).

| # | Sintoma | Causa | Correção |
|---|---|---|---|
| 1 | Redis morria com `setpriv: setresuid failed` | `cap_drop ALL` sem as capacidades que o entrypoint oficial precisa para o chown de `/data` e o setpriv | `cap_add: [CHOWN, SETUID, SETGID, DAC_OVERRIDE]` |
| 2 | Redis não reiniciava (`find: ./appendonlydir: Permission denied`) | No restart, o entrypoint root percorre o AOF (`appendonlydir` 0700 do uid redis) sem `DAC_OVERRIDE` | `DAC_OVERRIDE` incluído; provado com restart real |
| 3 | nginx com `read_only` falhava | Ele tenta criar `/var/cache/nginx` e `/var/run` | tmpfs `/var/cache/nginx:size=16m` e `/var/run:size=1m` |
| 4 | nginx falhava com `chown(101)` | O master roda como root e faz chown dos workers | `cap_add: [CHOWN, SETUID, SETGID]` (master root, workers nginx) |
| 5 | Certificado ilegível pelo nginx | O master root sem `DAC_OVERRIDE` não lê arquivos de outro uid | TLS com `root:root 0600` (documentado no runbook) |
| 6 | `tmpfs: [/tmp:size=…]` rejeitado | A forma de lista exige a string completa | `- "/tmp:size=64m,mode=1777"` |
| 7 | `/auth/*` e `/users/*` iam parar no frontend estático | A allowlist do proxy e do frontend não tinha as rotas usadas por `web/app.js` (`/users/me`, `/auth/logout`) | Allowlist ampliada em `deploy/nginx*.conf` e `deploy/frontend-nginx*.conf`: `auth`, `users`, `exchange-credentials`, `decisions`, `integrations`, `core`, `trading`, `sniper`, `test_rate_limit` |
| 8 | API escutava em `0.0.0.0` fixo | `main.py` tinha o host fixo | `settings.API_HOST` (default `0.0.0.0`); o host-net do Sandbox usa `127.0.0.1`. No VPS o Compose publica apenas `127.0.0.1:${API_HOST_PORT}` |

O teste `test_b18_infrastructure_security.py` foi ajustado: o conjunto permitido de capacidades agora é `{CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID}` para `db`, `redis` e `nginx`.

## 3. Stack completo em execução

Os serviços `db`, `db-init`, `redis`, `api`, `worker`, `frontend` e `nginx` subiram no projeto `zia-b19` e ficaram healthy. O `db-init` rodou as migrações Alembic até o head (`b16f4a9c8e21`, 55 tabelas). O heartbeat do worker reporta `healthy:true` e `trading_started:false`. O `/readyz` mostra `database.persistent=true`, `redis.persistent=true`, `live_trading_enabled=false` e `live_kill_switch=true`.

As sondas via proxy TLS (porta 18443) deram os seguintes resultados. O HTTP na porta 18080 redireciona com 301 para HTTPS. As respostas trazem HSTS, `X-Frame-Options DENY`, `nosniff`, `Referrer-Policy` e CSP. O TLS apresenta `CN=localhost`. `/metrics`, `/docs`, `/redoc` e `/openapi.json` retornam 404 no nginx. `/status`, `POST /order`, `/users/me`, `/auth/me`, `/auth/logout`, `/decisions` e `/exchange-credentials` retornam 401 da API, e o WS sem autenticação tem a conexão fechada. O frontend responde 200 com `<title>ZIA Trader — Sandbox</title>` e serve `/app.js`.

## 4. Persistência, restart e falha fechada

| Cenário | Resultado |
|---|---|
| `restart db redis api worker` | `/readyz` volta a 200; 55 tabelas e `alembic_version=b16f4a9c8e21` preservados no PostgreSQL; chave gravada no Redis (`b19:persist=ok`) sobrevive via AOF |
| Redis parado | `/readyz` → **503 `service_unhealthy`** direto e via proxy; `POST /order` continua exigindo auth (401); o worker termina com `Redis persistente obrigatório indisponível` (falha fechada) |
| Redis religado | `/readyz` volta a 200 |

## 5. Rollback de imagem por digest

A imagem candidata da B19 (`zia-trader:b19-candidate`) foi construída a partir do working tree atual e tem digest `sha256:bfa977bec70a217ca53dfd178ff458d8f61fc42d94abbf8df0db94c47d7ac502`. A imagem de referência é a B18, `sha256:ea8a7eee2ceca27b775aa04ae73dc432b3408fbe3df06f8310d12fbd00847f04`. As duas rodaram como `api` com o mesmo hardening (nonroot 10001, `--read-only`, `--cap-drop ALL`, `no-new-privileges`), apontando para o PostgreSQL e o Redis reais do stack. Os três passos — "deploy" v1, "deploy" v2 e rollback para v1 — responderam `/livez` 200 e `/readyz` 200, e a imagem em execução bateu com o digest pedido. O procedimento do runbook (B18.7) fica assim confirmado localmente.

O build no Sandbox exigiu `sudo docker build --network=host`, porque o kernel não tem bridge. Com o TLS `root:0700` presente, o build por um usuário comum falha com `checking context: can't stat deploy/tls`. No VPS o build deve rodar antes de provisionar o TLS, ou com root/CI, já que `deploy/tls` está no `.gitignore` e no `.dockerignore`.

## 6. Permissões das credenciais Testnet

Usei o env Testnet fornecido pelo usuário (`/home/ubuntu/upload/Sandbox-Testnet-v3.env`, base `https://testnet.binance.vision`) só para chamadas GET assinadas. Nenhum segredo foi impresso, gravado no repositório ou enviado para terceiros. `GET /api/v3/account` respondeu 200 com `canTrade=true` e `canWithdraw=true`. O endpoint `/sapi/v1/account/apiRestrictions` retorna 404 na Spot Testnet.

A leitura é a seguinte. A Testnet não permite desligar saque por API, e o saldo dela é fictício, então `canWithdraw=true` não representa risco financeiro real. A prova de que "saque desativado" vale para uma chave de **Mainnet** não pode ser feita aqui. Fica como **BLOCKED** e precisa ser conferida no painel da Binance antes de qualquer saldo real, junto com a restrição por IP. Nenhuma ordem foi enviada.

## 7. Dependências de desenvolvimento

`pip-audit 2.9.0 --disable-pip --no-deps -r requirements-dev.lock` não achou vulnerabilidades. O Playwright já está na versão mais recente publicada (1.66.1), então não houve upgrade.

## 8. Regressão

A suíte completa com PostgreSQL rodou com `.venv/bin/python -m pytest -q --deselect tests/test_b16_frontend_history.py::test_real_postgresql_pagination_provenance_and_isolation`: **925 passed, 0 failed, 8 skipped, 1 deselected** (176,22 s). Os 8 skips são os opt-in Testnet/KMS (`test_b4_real_integrations` ×5, `test_b4_user_data_stream` ×1, `test_aws_kms_integration` ×2). Os testes B18 de infraestrutura passaram com as capacidades novas. `docker compose config -q` valida staging, produção e o host-net do Sandbox. O `nginx -t` fora do container falha só por falta dos certificados montados, e os containers nginx em execução ficaram healthy.

## 9. Pendências e bloqueios

| Item | Estado |
|---|---|
| `docker compose up` com bridge real (VPS) | **BLOCKED** no Sandbox (kernel sem `iptables raw`); validado equivalente em host-net |
| TLS com certificado real, firewall e UFW | **BLOCKED** (VPS) |
| Prova de saque desativado em chave Mainnet | **BLOCKED** (requer conta Mainnet/painel; proibido) |
| IAM KMS real | **BLOCKED** (opt-in, sem credencial nesta sessão) |
| Soak e estabilidade contínua | **BLOCKED** (VPS) |
| Restart de `api` após restart simultâneo de `db` | Observado uma saída com código 3 no log (sem mensagem de erro) durante o restart em lote; com `restart: unless-stopped` (VPS) o Compose religa. No Sandbox o Compose não tem política de restart; subida explícita resolvida |

Produção continua **BLOCKED**. Nenhum modelo real foi promovido, nenhuma ordem real ou de Mainnet foi enviada, e não houve commit, push ou deploy.

## 10. Evidências

`docs/evidence/b19/` contém `compose_up_hostnet.log`, `stack_probes.log`, `restart_persistence.log`, `image_rollback.log`, `testnet_restrictions.log` e `compose_config.log`. O progresso e a continuidade estão em `docs/ENGINEERING_B19_CONTINUITY.md`.

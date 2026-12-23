# B19.1 — Checklist de Prontidão para Staging no VPS

Data: 2026-12-23 (AST). "Sandbox" = comprovado neste ambiente; "VPS" = obrigatoriamente validado na infraestrutura definitiva.

## A. Código e build

- [x] Sandbox — HEAD = GitHub `649a763…`; diferenças documentadas (`B19_1_GITHUB_SYNC_REPORT.md`)
- [x] Sandbox — 930 passed / 0 failed / 8 skipped (bloqueados externamente) / 1 deselected (rodado separadamente com PostgreSQL: 1 passed)
- [x] Sandbox — gitleaks sem segredos introduzidos por B4–B19
- [x] Sandbox — locks com hashes; `pip check` limpo; `pip-audit` dev 0 vulnerabilidades
- [x] Sandbox — Alembic head `b16f4a9c8e21`, 55 tabelas; backup/restore no CI
- [x] Sandbox — `docker compose config` válido para `docker-compose.yml` e `docker-compose.vps.yml`
- [ ] VPS — build das imagens no VPS (ou pull do registry) com digest registrado
- [ ] VPS — push do commit RC ao GitHub **após autorização**

## B. Configuração e segurança

- [x] Sandbox — `LIVE_TRADING_ENABLED=false`, `LIVE_KILL_SWITCH=true`, `AUTONOMOUS/MANUAL_TRADING_ENABLED=false`, `NEURAL_MODELS_ENABLED=false`
- [x] Sandbox — gates fail-closed (ordem manual rejeitada; WS exige auth; `/readyz` exige DB/Redis/Alembic)
- [x] Sandbox — credenciais de exchange cifradas; ownership por usuário; isolamento por `client_scope` (testes com PostgreSQL real)
- [x] Sandbox — API só em loopback (`API_HOST`), nginx com allowlist, TLS 1.2+ com chave `root:root 0600`, containers non-root/read-only + tmpfs
- [ ] VPS — `SECRET_KEY` forte e novo, `AUTH_PASSWORD`/senhas do DB gerados no VPS (não versionar)
- [ ] VPS — `AUTH_MODE=database` (revogação de sessão/logout server-side) — decisão de staging
- [ ] VPS — CORS restrito ao domínio de staging
- [ ] VPS — certificado TLS público (Let's Encrypt ou CA interna) e renovação

## C. Rede e infraestrutura (deferido ao VPS)

- [x] Sandbox — Compose completo em host-net; restart policy em todos os serviços; recuperação após restart simultâneo (21 s até ready, `RestartCount=0`); rollback por digest
- [ ] VPS — bridge network real com `backend`/`edge` (já definidas no `docker-compose.vps.yml`)
- [ ] VPS — firewall: expor apenas 443 (e 80 para ACME); bloquear 8000/5432/6379/8080
- [ ] VPS — volumes persistentes para PostgreSQL e Redis AOF, backup agendado e teste de restore
- [ ] VPS — health checks de todos os serviços em condição real; alertas Prometheus ativos

## D. Integrações externas (bloqueadores externos — não executados no Sandbox)

- [ ] VPS — **Binance Spot Testnet**: chaves reais (`BINANCE_TESTNET_KEY/SECRET`), conta `canTrade`, `canWithdraw=false`, IP allowlist; ativar os 6 testes opt-in (`test_b4_real_integrations`, `test_b4_user_data_stream`) e a validação de região (HTTP 451 se a região do VPS não for aceita)
- [ ] VPS — **Mainnet**: prova de que as permissões da API key têm saque desabilitado (`canWithdraw=false`) antes de qualquer arm; live permanece **desligado** no staging
- [ ] VPS — **AWS KMS** (envelope de credenciais): chave `ZIA_AWS_KMS_KEY_ID`, IAM mínimo (`kms:Encrypt/Decrypt/GenerateDataKey`) validado; ativar os 2 testes opt-in de KMS
- [ ] VPS — provedor de notícias e feed Binance público real (`data-api.binance.vision`)

## E. Operacional (deferido ao VPS)

- [ ] Soak test (≥ 72 h) com worker, WS e reconexão
- [ ] Validação operacional do paper trading autônomo (quando decidido)
- [ ] Treinamento real dos modelos (transformer/LSTM/ensemble) e recalibração; só então avaliar `production_eligible`
- [ ] Runbook de incidentes revisado: ver `VPS_DEPLOYMENT_RUNBOOK.md`

## F. Testes não executados / bloqueados

| Teste | Status | Motivo |
|---|---|---|
| `test_b4_real_integrations` (Testnet ×3, KMS ×2) | 5 skipped | Sem `BINANCE_TESTNET_KEY/SECRET` / `ZIA_AWS_KMS_KEY_ID` no env do Sandbox |
| `test_b4_user_data_stream` (WS Testnet) | 1 skipped | Idem |
| `test_aws_kms_integration` ×2 | 2 skipped | Idem |
| `test_b16_frontend_history::test_real_postgresql_pagination_provenance_and_isolation` | 1 deselected → **1 passed** em execução separada | Excluído da rodada principal por uso de banco dedicado |
| Stress/soak, treino pesado, live | Não executados | Restrição do prompt: somente VPS |

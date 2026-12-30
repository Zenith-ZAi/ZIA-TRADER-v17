# ENGINEERING_B19_4_VPS_READINESS

Data: 2026-12-29 · Classificação: **READY FOR CONTROLLED VPS STAGING · PRODUCTION NOT ACCEPTED**

## 1. O que está validado no Sandbox (B19.4)

- Integridade de código (236 arquivos Python, 0 erros de sintaxe, 0 TODO/NotImplementedError).
- Autenticação multi-usuário (`AUTH_MODE=database`) e ponte de escopo tenant-scoped (`core/auth_scope_bridge.py`).
- Cofre KMS (`security/credential_vault.py` e `core/credential_vault.py`) validado com provedores controlados/simulados.
- Gateway read-only (`execution/exchange_gateway.py`) + `BinanceSpotTestnetReadOnlyAdapter` validado com testes determinísticos e conectividade real controlada na Binance Spot Testnet (`balances=550, open_orders=0, trades=0`, nenhuma ordem enviada).
- Motor autoritativo do ledger (`core/authoritative_ledger.py`) validado com datasets sintéticos determinísticos (fills, fees, funding, cashflows, idempotência, reconciliação, restart recovery e isolamento de classes de evidência).
- Votação de IA (`Transformer 0.30 / LSTM 0.30 / Ensemble 0.40`) e Execution Gates G1–G12 validados fail-closed com live trading desabilitado.
- Frontend React 19 + Vite 8 build limpo (sem sourcemaps) e 20/20 rotas validadas contra o FastAPI.
- Alembic cabeça única (`d8a11c4e52f0`) com upgrade limpo e `alembic check` em PostgreSQL 16.
- `docker-compose.vps.yml` e `.env.{staging,vps,production}.example` alinhados para `AUTH_MODE=database`.

## 2. Bloqueadores Externos e Procedimento Obrigatório na VPS Dedicada

| Item | Status | Bloqueador / Ambiente Necessário | Procedimento na VPS |
|---|---|---|---|
| AWS KMS / IAM real | **PENDING** | Credenciais IAM dedicadas e CMK na região da VPS | Configurar `CREDENTIAL_VAULT_BACKEND=aws-kms`, `CREDENTIAL_VAULT_KMS_KEY_ID` e testar `store/retrieve/rotate/revoke` |
| Rotação de credenciais | **PENDING** | Chaves de Testnet/CoinGecko/Alpha Vantage/NewsAPI compartilhadas em arquivo/chat | Rotacionar todas as chaves antes do staging contínuo; nunca reutilizar chaves expostas |
| TLS público, domínio e firewall | **PENDING** | IP fixo, DNS, certificado válido em `/etc/zia/staging/tls` (`0700`) e rede bridge Docker | Subir `docker-compose.vps.yml`, validar `vps_preflight.py --strict`, TLS 1.2/1.3 e `/metrics` 404 externo |
| Treino pesado de IA e qualificação OOS | **PENDING** | CPU/GPU dedicada, walk-forward multi-fold e avaliação em volatilidade real | Treinar Transformer/LSTM/Ensemble em dados certificados; promover somente após aprovação nos gates OOS (G4) |
| Soak test ≥ 72h e stress test | **PENDING** | Infraestrutura contínua 24/7 na VPS | Executar em modo `shadow` / `paper` / Testnet monitorado por ≥ 72h com monitoramento Prometheus e teste real de `pg_dump`/`pg_restore` |
| Saque desativado em chave Mainnet & Live Trading | **BLOCKED** | Política de segurança e autorização explícita de produção | Manter `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`, `LIVE_KILL_SWITCH=true` até aceitação formal de staging |

## 3. Procedimento Seguro de Rollback

1. Reverter código via `git revert -m 1 <merge-sha>` ou retornar à tag `v17.0.0-b19.1-rc1` (`c47173b`).
2. Reverter containers via digest anterior (`APP_IMAGE` / `FRONTEND_IMAGE`) sem nunca executar `docker compose down -v`.
3. Em caso de rollback de schema, restaurar backup lógico `pg_restore` pré-deploy (migrations append-only bloqueiam downgrade quando há registros).

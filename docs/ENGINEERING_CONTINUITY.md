# ENGINEERING_CONTINUITY — ZIA-TRADER-v17

Atualizado: 2026-12-31 (B19.5).

## Arquitetura consolidada

- FastAPI (`main.py`, `api/routers/*`) + worker (`worker.py`) + React/Vite (`frontend/`) + PostgreSQL (Alembic, cabeça `d8a11c4e52f0`) + Redis.
- Dados públicos reais: `infra/binance_public_gateway.py` (`data-api.binance.vision`, WS `data-stream.binance.vision`), proveniência `real_market`.
- Provedores externos gratuitos: `infra/external_providers.py` (interface `ProviderResult`, isolamento de falhas).
- Execução: `BinanceSpotTestnetReadOnlyAdapter` (leitura), `BinanceSpotTestnetExecutionAdapter` (execução Testnet limitada e autorizada), `BinanceSpotAdapter` (sandbox), `MainnetAdapter` (bloqueado por gates). Hosts são allowlisted; Mainnet sempre rejeitado fora dos gates live.
- Ledger autoritativo: `core/authoritative_ledger.py` (append-only, classes `simulated`/`testnet`/`production`; backtest nunca compartilha escopo).
- Gates G1–G12: `execution/trading_gates.py`. Pesos de IA: 0.30/0.30/0.40 (`core/model_voting.py`).

## Escopo autorizado (B19.5)

Auditoria, implementação e testes no Sandbox; PR consolidado sem merge; fechamento confirmado dos PRs #37/#49; exclusão das 38 branches remotas antigas (autorizada pelo usuário em 2026-12-30).

## Comandos de validação

```bash
TEST_DATABASE_URL=postgresql+psycopg2://zia:***@localhost:5432/zia_test ZIA_REDIS_TEST_URL=redis://localhost:6379/15 python -m pytest -q
python -m pytest -q tests/test_b195_*.py
python3 scripts/ci/react_api_contract_check.py
(cd frontend && npm ci && npm run build)
DATABASE_URL=$TEST_DATABASE_URL alembic upgrade head && alembic check
bash scripts/deploy_rollback.sh --to-api-image sha256:<digest>   # dry-run
```

## Riscos e pendências externas

Ver §7 do relatório B19.5: HOLD do Ensemble como `ready`, G12 sem writer, pattern_memory, painéis incompletos; VPS: KMS/IAM, TLS/firewall, credenciais Testnet, rotação, soak, treino/OOS.

## Rollback

`git revert -m 1 <merge-sha>` · `scripts/deploy_rollback.sh` (sem `down -v`) · `scripts/db_restore.sh` com backup pré-deploy.

## Próxima ação exata

Aguardar revisão e CI verde do PR B19.5 e autorização explícita para merge; depois iniciar staging controlado na VPS com `LIVE_TRADING_ENABLED=false`.

# ENGINEERING_B19_5_TEST_EVIDENCE

Data: 2026-12-31 · Branch: `engineering/b19-5-final-consolidation` · Commit validado em worktree limpa: `ddf75f47f1b26bfaa644eb91dc0f835ceb69c7e6`

## 1. Execuções

| Validação | Comando | Resultado exato | Ambiente |
|---|---|---|---|
| Suíte completa | `TEST_DATABASE_URL=postgresql+psycopg2://zia:***@localhost:5432/zia_test ZIA_REDIS_TEST_URL=redis://localhost:6379/15 python -m pytest -q` | **1012 passed, 0 failed, 11 skipped** (197,82 s) | PostgreSQL 16, Redis 7 |
| Worktree limpa | `ci_simulate.sh --repo . --ref ddf75f4 -- python -m pytest -q` | **1012 passed, 0 failed, 11 skipped** (192,74 s) | idem, sem arquivos locais |
| Focados B19.5 | `python -m pytest -q tests/test_b195_*.py` | **28 passed, 0 failed, 0 skipped** | MockTransport; nenhuma ordem enviada |
| Compilação | `python -W error::SyntaxWarning -m compileall -q -x '(^\|/)\.venv/' .` | 0 erros, 0 warnings | — |
| Alembic | `alembic heads && alembic upgrade head && alembic check` | 1 head `d8a11c4e52f0`; `No new upgrade operations detected` | PostgreSQL 16 |
| Contrato React ↔ FastAPI | `python3 scripts/ci/react_api_contract_check.py` | `CONTRACT_OK` | — |
| Build React | `npm ci && npm run build` | PASSED, 0 `.map` | Node 22.23.4, Vite |
| Baseline pré-B19.5 | mesma suíte em `ffcf620` (sem Redis) | 967 passed, 28 skipped | PostgreSQL 16 |

## 2. Cobertura das novas suítes

- `test_b195_public_gateway.py` (9): rejeição de hosts de trading/Testnet e de WS; validação de nomes de stream; sync de relógio, candles fechadas, dedupe por open time, frescor (`MarketDataStale`); filtros com floor de qty/tick e minNotional, cache `exchangeInfo`; order book (bid/ask/mid/spread), ticker 24h (volatilidade de range), trades deduplicados; 418 → cooldown, 429 → retry `Retry-After`, orçamento de peso 1M; retry limitado em 5xx com erro sanitizado; volatilidade realizada; normalizador WS (dedupe, obsoleto, reconexão).
- `test_b195_external_providers.py` (7): CoinGecko (header de chave, sem chave na URL, cache); credenciais ausentes → `missing_credentials` sem crash; GDELT/FRED/brapi/NewsAPI normalização e descarte de URLs http; Alpha Vantage `Note` → `rate_limited`; allowlist bloqueia host não listado; registry isola falha de um provedor; arquivo histórico Binance (SHA-256, rejeição de candle inválido, nome malicioso).
- `test_b195_testnet_execution_adapter.py` (7): hosts, escopo, LIVE ligado, autorização ausente, caps; floor de precisão e caps; assinatura HMAC sem vazar segredo; idempotência (POST não duplicado); timeout → reconciliação por `origClientOrderId` sem reenvio + fatos de ledger `testnet`; `UNKNOWN` sem consumir orçamento; rejeição, fills parciais, `emergency_stop` bloqueando novas ordens; max open orders e variantes de filtros.
- `test_b195_ledger_infra_frontend.py` (5): backtest não pode existir como conta de ledger e mistura de evidências bloqueada; gate do ledger bloqueia sem evidência; compose VPS com LIVE desligado e limites de recursos; rollback dry-run, sem comandos destrutivos, rejeita referência inválida; frontend passa `symbol` ao `/market` e exibe badges de ambiente; ausência de segredos hardcoded.

## 3. Skips (11)

Ver seção 5 do `ENGINEERING_B19_5_FINAL_SANDBOX_READINESS_REPORT.md`. Logs completos locais em `docs/evidence/b195/` (não versionados por `*.log`).

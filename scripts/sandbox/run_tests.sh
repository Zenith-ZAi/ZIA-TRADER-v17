#!/usr/bin/env bash
# Executa suítes do ZIA-TRADER-v17 em modo reprodutível.
#
# Uso:
#   bash scripts/sandbox/run_tests.sh unit         # sem serviços externos
#   bash scripts/sandbox/run_tests.sh integration  # exige PostgreSQL local
#   bash scripts/sandbox/run_tests.sh regression   # suíte completa (com PostgreSQL)
#   bash scripts/sandbox/run_tests.sh focused tests/test_model_registry.py
#
# Saída: log em .engineering/logs/pytest-<modo>-<timestamp>.log
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"
MODE="${1:-regression}"
shift || true

mkdir -p .engineering/logs
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
LOG=".engineering/logs/pytest-${MODE}-${STAMP}.log"

# shellcheck disable=SC1091
source .venv/bin/activate
export PATH="/usr/lib/postgresql/16/bin:${PATH}"
if pg_isready -h 127.0.0.1 -p 5432 >/dev/null 2>&1; then
  export TEST_DATABASE_URL="${TEST_DATABASE_URL:-postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test}"
fi

# B4: com Redis local ativo, os testes de servico real rodam em vez de serem
# pulados. Sem Redis (ex.: CI) eles ficam SKIPPED — nenhum servico obrigatorio.
if [[ -z "${ZIA_REDIS_TEST_URL:-}" ]] && command -v redis-cli >/dev/null 2>&1 \
   && redis-cli -h 127.0.0.1 -p 6379 ping >/dev/null 2>&1; then
  export ZIA_REDIS_TEST_URL="redis://127.0.0.1:6379/0"
fi

case "$MODE" in
  unit)
    unset TEST_DATABASE_URL
    unset ZIA_REDIS_TEST_URL
    python -m pytest -q tests -m "not integration" "$@" 2>&1 | tee "$LOG"
    ;;
  integration)
    if [[ -z "${TEST_DATABASE_URL:-}" ]]; then
      echo "ERRO: PostgreSQL indisponível. Rode scripts/sandbox/setup_environment.sh" >&2
      exit 2
    fi
    python -m pytest -q tests/test_model_registry.py tests/test_database_migrations.py \
      tests/test_postgres_backup_restore.py "$@" 2>&1 | tee "$LOG"
    ;;
  regression)
    python -m pytest -q "$@" 2>&1 | tee "$LOG"
    ;;
  focused)
    python -m pytest -q "$@" 2>&1 | tee "$LOG"
    ;;
  *)
    echo "Modo inválido: $MODE" >&2
    exit 2
    ;;
esac

STATUS=${PIPESTATUS[0]}
echo "status=${STATUS} log=${LOG}"
exit "$STATUS"

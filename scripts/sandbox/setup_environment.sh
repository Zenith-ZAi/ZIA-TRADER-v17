#!/usr/bin/env bash
# Reproduz o ambiente do CI (Python 3.12 + uv pip sync --torch-backend cpu)
# e sobe um PostgreSQL 16 local para as integrações que exigem TEST_DATABASE_URL.
#
# Uso: bash scripts/sandbox/setup_environment.sh [--skip-postgres]
# Idempotente: pode ser reexecutado após reset do Sandbox.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

SKIP_POSTGRES=0
[[ "${1:-}" == "--skip-postgres" ]] && SKIP_POSTGRES=1

echo "[1/4] Virtualenv .venv"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

echo "[2/4] Sincronizando requirements.lock (CPU)"
python -m pip install --quiet --upgrade pip uv
uv pip sync --python .venv/bin/python --torch-backend cpu requirements.lock
uv pip check

echo "[3/4] compileall"
# Exclui .venv: as dependências de terceiros emitem SyntaxWarning que poluem o log.
python -m compileall -q -x '(^|/)\.venv/' .

if [[ "$SKIP_POSTGRES" == "1" ]]; then
  echo "[4/4] PostgreSQL ignorado por flag; integrações de banco ficarão SKIPPED"
  exit 0
fi

echo "[4/4] PostgreSQL 16 local"
if ! command -v pg_ctlcluster >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq postgresql postgresql-contrib
fi
sudo pg_ctlcluster 16 main start 2>/dev/null || true
for _ in $(seq 1 30); do
  sudo -u postgres psql -tAc "SELECT 1" >/dev/null 2>&1 && break
  sleep 1
done
sudo -u postgres psql -q -c "ALTER USER postgres PASSWORD 'postgres';"
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='zia_test'" | grep -q 1 \
  || sudo -u postgres createdb zia_test

cat <<'EOF'

Ambiente pronto. Exporte antes de testar:

  source .venv/bin/activate
  export PATH=/usr/lib/postgresql/16/bin:$PATH
  export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"

Ou use: bash scripts/sandbox/run_tests.sh integration
EOF

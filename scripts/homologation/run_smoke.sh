#!/usr/bin/env bash
# Executa o smoke test de homologacao em qualquer host com saida de rede
# permitida pela exchange (o Sandbox Manus e bloqueado com HTTP 451 no demo).
#
# Uso:
#   1. copie `teste_testnet.py` e `.env` para o host;
#   2. `bash scripts/homologation/run_smoke.sh`
#
# O script cria um venv isolado para nao tocar no ambiente do projeto.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

if [ ! -f .env ]; then
  echo "[ERRO] .env ausente em $ROOT" >&2
  exit 2
fi

if [ ! -d .venv-homolog ]; then
  python3 -m venv .venv-homolog
fi

# shellcheck disable=SC1091
. .venv-homolog/bin/activate
pip install --quiet --upgrade pip
pip install --quiet binance-connector python-dotenv

exec python teste_testnet.py

#!/usr/bin/env bash
# Redis dedicado de teste (B4-RL) — banco 15, loopback, sem AOF.
#
#   bash scripts/sandbox/redis_test_env.sh start|stop|status|env
#
# `start` sobe a instância (scripts/sandbox/redis_local.sh), valida PING e grava
# ~/.zia/redis.env com ZIA_REDIS_TEST_URL. `env` imprime a linha de export para
# uso manual. O banco 15 isola os testes do banco 0 da aplicação; nenhum teste
# chama FLUSHDB (as chaves têm prefixo único e são removidas no próprio teste).
set -euo pipefail

PORT="${ZIA_REDIS_PORT:-6379}"
DB="${ZIA_REDIS_TEST_DB:-15}"
URL="redis://127.0.0.1:${PORT}/${DB}"
ENV_FILE="${HOME}/.zia/redis.env"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

start() {
    bash "$ROOT/scripts/sandbox/redis_local.sh" start
    if ! redis-cli -h 127.0.0.1 -p "$PORT" -n "$DB" ping | grep -q PONG; then
        echo "ERRO: banco ${DB} não respondeu PING" >&2
        exit 1
    fi
    mkdir -p "$(dirname "$ENV_FILE")"
    umask 077
    printf 'export ZIA_REDIS_TEST_URL=%s\n' "$URL" > "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "ZIA_REDIS_TEST_URL=${URL} (gravado em ${ENV_FILE})"
}

case "${1:-status}" in
    start) start ;;
    stop) bash "$ROOT/scripts/sandbox/redis_local.sh" stop ;;
    status)
        bash "$ROOT/scripts/sandbox/redis_local.sh" status
        redis-cli -h 127.0.0.1 -p "$PORT" -n "$DB" dbsize
        ;;
    env) echo "export ZIA_REDIS_TEST_URL=${URL}" ;;
    *) echo "uso: $0 start|stop|status|env" >&2; exit 2 ;;
esac

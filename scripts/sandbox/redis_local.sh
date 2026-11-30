#!/usr/bin/env bash
# Redis local de teste (B4) — instância efêmera, ligada a 127.0.0.1.
#
#   bash scripts/sandbox/redis_local.sh start|stop|status|url
#
# Não usa systemd (o Sandbox bloqueia start de serviços). Dados em /tmp para
# não poluir o repositório. Sem senha porque escuta apenas em loopback.
set -euo pipefail

PORT="${ZIA_REDIS_PORT:-6379}"
DIR="${ZIA_REDIS_DIR:-/tmp/zia-redis}"
PIDFILE="$DIR/redis.pid"
LOGFILE="$DIR/redis.log"
CONF="$DIR/redis.conf"
URL="redis://127.0.0.1:${PORT}/0"

require_binary() {
    command -v redis-server >/dev/null 2>&1 || {
        echo "ERRO: redis-server ausente. Instale com: sudo apt-get install -y redis-server" >&2
        exit 1
    }
}

write_conf() {
    mkdir -p "$DIR"
    cat > "$CONF" <<EOF
bind 127.0.0.1
port $PORT
protected-mode yes
daemonize yes
pidfile $PIDFILE
logfile $LOGFILE
dir $DIR
save ""
appendonly no
maxmemory 256mb
maxmemory-policy noeviction
EOF
}

is_running() {
    [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null
}

ping_ok() {
    redis-cli -h 127.0.0.1 -p "$PORT" ping 2>/dev/null | grep -q PONG
}

case "${1:-status}" in
    start)
        require_binary
        if is_running && ping_ok; then
            echo "Redis já ativo em $URL"
            exit 0
        fi
        write_conf
        redis-server "$CONF"
        for _ in $(seq 1 40); do
            ping_ok && break
            sleep 0.1
        done
        if ping_ok; then
            echo "Redis ativo em $URL (pid $(cat "$PIDFILE"), versão $(redis-server --version | awk '{print $3}'))"
        else
            echo "ERRO: Redis não respondeu; veja $LOGFILE" >&2
            tail -5 "$LOGFILE" >&2 || true
            exit 1
        fi
        ;;
    stop)
        if is_running; then
            kill "$(cat "$PIDFILE")" 2>/dev/null || true
            for _ in $(seq 1 40); do
                ping_ok || break
                sleep 0.1
            done
            echo "Redis parado"
        else
            echo "Redis não estava ativo"
        fi
        rm -f "$PIDFILE"
        ;;
    status)
        if ping_ok; then
            echo "ATIVO $URL (version=$(redis-cli -h 127.0.0.1 -p "$PORT" info server | awk -F: '/redis_version/{print $2}' | tr -d '\r'))"
        else
            echo "INATIVO (porta $PORT)"
            exit 1
        fi
        ;;
    url)
        echo "$URL"
        ;;
    *)
        echo "uso: $0 start|stop|status|url" >&2
        exit 2
        ;;
esac

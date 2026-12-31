#!/usr/bin/env bash
# B19.5 — Controlled deployment rollback for the dedicated VPS (docker-compose.vps.yml).
#
# Never destroys data: it NEVER runs `docker compose down`, `down -v` or drops
# volumes. It only repoints APP_IMAGE / FRONTEND_IMAGE to a previously
# validated image reference and recreates the stateless services
# (api, worker, frontend). The database schema is append-only: schema rollback
# is done exclusively by restoring a pre-deploy logical backup
# (scripts/db_restore.sh) taken with scripts/db_backup.sh.
#
# Usage:
#   scripts/deploy_rollback.sh --to-api-image sha256:... [--to-frontend-image sha256:...] \
#       [--env-file /etc/zia/staging/vps.env] [--apply]
#
# Default is DRY-RUN: prints the exact commands without executing them.
# --apply must be passed explicitly by the operator after approval.
set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.vps.yml}"
ENV_FILE="${ENV_FILE:-}"
TO_API_IMAGE=""
TO_FRONTEND_IMAGE=""
APPLY="no"

die() { printf 'ERRO: %s\n' "$1" >&2; exit 2; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        --to-api-image) TO_API_IMAGE="${2:-}"; shift 2 ;;
        --to-frontend-image) TO_FRONTEND_IMAGE="${2:-}"; shift 2 ;;
        --env-file) ENV_FILE="${2:-}"; shift 2 ;;
        --apply) APPLY="yes"; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) die "argumento desconhecido: $1" ;;
    esac
done

[[ -f "$COMPOSE_FILE" ]] || die "compose file não encontrado: $COMPOSE_FILE"
[[ -n "$TO_API_IMAGE" || -n "$TO_FRONTEND_IMAGE" ]] || die "informe --to-api-image e/ou --to-frontend-image"
for ref in "$TO_API_IMAGE" "$TO_FRONTEND_IMAGE"; do
    [[ -z "$ref" || "$ref" =~ ^[A-Za-z0-9._/:@-]+$ ]] || die "referência de imagem inválida"
done

args=(-f "$COMPOSE_FILE")
[[ -n "$ENV_FILE" ]] && args+=(--env-file "$ENV_FILE")
compose=(docker compose "${args[@]}")

# 1) Never run destructive compose commands from here.
grep -qE 'down([[:space:]]+-v)?' <<<"${compose[*]}" && die "comando destrutivo detectado"

# 2) Export the target images for this invocation only (no secrets printed).
export_imgs=()
[[ -n "$TO_API_IMAGE" ]] && export_imgs+=("APP_IMAGE=$TO_API_IMAGE")
[[ -n "$TO_FRONTEND_IMAGE" ]] && export_imgs+=("FRONTEND_IMAGE=$TO_FRONTEND_IMAGE")

# 3) Recreate only stateless services, keeping db/redis and their volumes intact.
services=(api worker)
[[ -n "$TO_FRONTEND_IMAGE" ]] && services+=(frontend)
run=(env "${export_imgs[@]}" "${compose[@]}" up -d --no-deps "${services[@]}")

printf 'Plano de rollback (dados e volumes preservados; sem comandos destrutivos):\n'
printf '  1. Imagens alvo: %s\n' "${export_imgs[*]:-<nenhuma>}"
printf '  2. Serviços recriados: %s\n' "${services[*]}"
printf '  3. Comando: %s\n' "${run[*]}"
printf '  4. Verificação: docker compose %s ps && curl -fsS http://127.0.0.1:${API_HOST_PORT:-8000}/readyz\n' "${args[*]}"
printf '  5. Se o schema precisar voltar: scripts/db_restore.sh <backup.dump> (backup pré-deploy obrigatório)\n'

if [[ "$APPLY" != "yes" ]]; then
    printf 'DRY-RUN: nada foi alterado. Repita com --apply após aprovação.\n'
    exit 0
fi

if ! command -v docker >/dev/null 2>&1; then
    die "docker CLI indisponível"
fi
"${run[@]}"
printf 'Rollback aplicado. Volumes e dados foram preservados.\n'

#!/usr/bin/env bash
set -Eeuo pipefail

: "${DATABASE_URL:?DATABASE_URL deve apontar explicitamente para o banco de destino}"
BACKUP_FILE="${1:-}"
if [[ -z "$BACKUP_FILE" || ! -f "$BACKUP_FILE" ]]; then
  echo "Uso: DATABASE_URL=<destino vazio> $0 <arquivo.dump>" >&2
  exit 2
fi
# B18: fail closed on missing/tampered checksums.
CHECKSUM_FILE="$BACKUP_FILE.sha256"
if [[ ! -f "$CHECKSUM_FILE" && ! -f "$(dirname "$BACKUP_FILE")/SHA256SUMS" ]]; then
  echo "Checksum obrigatório ausente: <dump>.sha256 ou SHA256SUMS na mesma pasta." >&2
  exit 3
fi
(
  cd "$(dirname "$BACKUP_FILE")"
  if [[ -f "$(basename "$CHECKSUM_FILE")" ]]; then
    sha256sum --check "$(basename "$CHECKSUM_FILE")" >&2
  else
    grep -E "  \.?/?(ziabackup)?/?$(basename "$BACKUP_FILE" | sed 's/[.]/[.]/g')\$" SHA256SUMS | sha256sum --check --strict
  fi
)

# Never print credentials. Parse only host/database; SQLAlchemy URI is not libpq.
python3 - "$BACKUP_FILE" <<'PY'
import os, re, socket, subprocess, sys
from urllib.parse import urlparse, unquote
raw = os.environ["DATABASE_URL"].replace("postgresql+psycopg2://", "postgresql://", 1)
url = urlparse(raw)
if url.scheme not in {"postgresql", "postgres"} or not url.hostname:
    raise SystemExit("Destino deve ser PostgreSQL explícito")
name = unquote(url.path.lstrip("/"))
approved = os.getenv("RESTORE_OPERATOR_APPROVED", "false").lower() == "true"
confirm = os.getenv("RESTORE_CONFIRM_DATABASE", "")
loopback = url.hostname in {"127.0.0.1", "localhost", "::1"}
if not loopback and (not approved or confirm != name):
    raise SystemExit("Destino remoto exige RESTORE_OPERATOR_APPROVED=true e RESTORE_CONFIRM_DATABASE exato")
if approved and confirm != name:
    raise SystemExit("RESTORE_CONFIRM_DATABASE não corresponde ao banco")
if os.getenv("SOURCE_DATABASE_URL"):
    source = os.environ["SOURCE_DATABASE_URL"].replace("postgresql+psycopg2://", "postgresql://", 1)
    if urlparse(source).path.rstrip("/") == url.path.rstrip("/") and urlparse(source).hostname == url.hostname:
        raise SystemExit("Origem e destino são o mesmo banco; restore bloqueado")
# Connection string supplied via PGHOSTADDR/PGPORT, not as a password argument.
# Only tables in public schema count: a completely empty database is required.
env = os.environ.copy()
env.update({"PGHOSTADDR": socket.gethostbyname(url.hostname), "PGPORT": str(url.port or 5432), "PGDATABASE": name, "PGUSER": unquote(url.username or "")})
if url.password:
    env["PGPASSWORD"] = unquote(url.password)
query = "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE';"
result = subprocess.run(["psql", "-X", "-tAc", query], env=env, text=True, capture_output=True, timeout=15)
if result.returncode != 0:
    raise SystemExit("Destino indisponível; detalhes omitidos para proteger credenciais")
if int(result.stdout.strip() or "0") != 0:
    raise SystemExit("Destino já contém tabelas; restauração sobre dados existentes proibida")
print("Destino vazio verificado; restoring with exit-on-error and no destructive cleanup.")
# Never --clean/--if-exists. A collision must abort, not overwrite user data.
result = subprocess.run(["pg_restore", "--dbname", name, "--exit-on-error", "--no-owner", "--no-privileges", sys.argv[1]], env=env, text=True, capture_output=True, timeout=900)
if result.returncode != 0:
    # stderr may contain object identifiers, never print database credentials.
    safe_error = re.sub(r"(?i)(password|token|secret)\s*[=:]\s*\S+", r"\1=[REDACTED]", result.stderr)[:1000]
    raise SystemExit(f"Restauração falhou (exit {result.returncode}): {safe_error}")
print("Restauração concluída no banco de destino explicitamente verificado.")
PY

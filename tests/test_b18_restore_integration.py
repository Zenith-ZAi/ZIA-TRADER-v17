"""B18: backup -> restore real em PostgreSQL isolado, sem tocar no banco de teste original.

Cada execução copia a base TEST_DATABASE_URL como template (somente leitura), faz
backup com scripts/db_backup.sh, restaura com scripts/db_restore.sh em um banco
vazio e compara fingerprints tabela a tabela (contagem + md5 do conteúdo ordenado).
"""
from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

import psycopg2
import pytest
from psycopg2 import sql
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL não configurada; restore real roda no PostgreSQL isolado",
)


def _libpq(url) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def _fingerprints(url) -> dict[str, list]:
    result: dict[str, list] = {}
    with psycopg2.connect(_libpq(url)) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename LIMIT 500")
            for (table,) in cursor.fetchall():
                ident = sql.Identifier("public", table)
                cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(ident))
                count = cursor.fetchone()[0]
                cursor.execute(
                    sql.SQL(
                        "SELECT md5(COALESCE(string_agg(row_to_json(t)::text, E'\\n' ORDER BY row_to_json(t)::text), '')) FROM {} AS t"
                    ).format(ident)
                )
                result[table] = [count, cursor.fetchone()[0]]
    return result


def _admin():
    admin = psycopg2.connect(_libpq(make_url(os.environ["TEST_DATABASE_URL"]).set(database="postgres")))
    admin.autocommit = True
    return admin


def _drop(admin, name: str) -> None:
    with admin.cursor() as cursor:
        cursor.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (name,))
        cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def _empty_db(admin, name: str) -> None:
    with admin.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def test_b18_backup_restore_roundtrip_with_checksum_fingerprint_and_alembic(tmp_path):
    base = make_url(os.environ["TEST_DATABASE_URL"])
    suffix = uuid.uuid4().hex[:10]
    source_name, target_name, nonempty_name = f"zia_b18_src_{suffix}", f"zia_b18_rt_{suffix}", f"zia_b18_busy_{suffix}"
    source_url = base.set(database=source_name)
    target_url = base.set(database=target_name)
    nonempty_url = base.set(database=nonempty_name)
    admin = _admin()
    created: list[str] = []
    evidence: dict = {"source": source_name, "target": target_name}
    try:
        # Template copy: o banco original de testes nunca é modificado.
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(source_name), sql.Identifier(base.database)))
        created.append(source_name)
        before = _fingerprints(source_url)
        assert before, "fonte precisa ter tabelas aplicadas"
        backup_dir = tmp_path / "backups"
        env = {**os.environ, "DATABASE_URL": _libpq(source_url), "BACKUP_DIR": str(backup_dir)}
        backup = subprocess.run(["bash", str(ROOT / "scripts/db_backup.sh")], env=env, text=True, capture_output=True, timeout=120)
        assert backup.returncode == 0, backup.stderr
        dumps = list(backup_dir.glob("zia-*.dump"))
        assert len(dumps) == 1 and dumps[0].with_suffix(".dump.sha256").exists()
        assert (backup_dir.stat().st_mode & 0o777) == 0o700
        evidence["backup_sha256_file"] = dumps[0].name + ".sha256"

        _empty_db(admin, target_name); created.append(target_name)
        restore_env = {**os.environ, "DATABASE_URL": _libpq(target_url), "SOURCE_DATABASE_URL": _libpq(source_url)}
        restore = subprocess.run(["bash", str(ROOT / "scripts/db_restore.sh"), str(dumps[0])], env=restore_env, text=True, capture_output=True, timeout=300)
        assert restore.returncode == 0, (restore.stdout + restore.stderr)[-1500:]
        assert "Destino vazio verificado" in restore.stdout
        assert before == _fingerprints(target_url)
        with psycopg2.connect(_libpq(target_url)) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT version_num FROM alembic_version LIMIT 1")
            alembic_head = cursor.fetchone()[0]
        assert alembic_head
        evidence["tables_compared"] = len(before)
        evidence["rows_total"] = sum(v[0] for v in before.values())
        evidence["alembic_version"] = alembic_head

        # Destino não vazio deve ser recusado sem alterar dados.
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(nonempty_name), sql.Identifier(source_name)))
        created.append(nonempty_name)
        busy_before = _fingerprints(nonempty_url)
        busy = subprocess.run(["bash", str(ROOT / "scripts/db_restore.sh"), str(dumps[0])], env=restore_env | {"DATABASE_URL": _libpq(nonempty_url)}, text=True, capture_output=True, timeout=60)
        assert busy.returncode != 0 and "proibida" in busy.stderr
        assert busy_before == _fingerprints(nonempty_url)
        # Destino remoto sem aprovação explícita é recusado.
        remote = subprocess.run(["bash", str(ROOT / "scripts/db_restore.sh"), str(dumps[0])], env={**os.environ, "DATABASE_URL": "postgresql://u:super-secret-pw@203.0.113.10:5432/prod"}, text=True, capture_output=True, timeout=60)
        assert remote.returncode != 0 and "remoto" in remote.stderr and "super-secret-pw" not in remote.stdout + remote.stderr
        evidence.update(status="ok", nonempty_refused=True, remote_unapproved_refused=True, password_leak=False)
    finally:
        for name in reversed(created):
            _drop(admin, name)
        admin.close()
        (ROOT / "docs/evidence/b18").mkdir(parents=True, exist_ok=True)
        (ROOT / "docs/evidence/b18/restore_integration_evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")

#!/usr/bin/env python3
"""Executa a evidência real da B4 (KMS AWS, Binance Testnet, user-data stream
via WebSocket API e Redis) com credenciais privadas carregadas de
`~/.zia/b4.env` e `~/.zia/redis.env`.

Uso:
    python scripts/homologation/b4_real_evidence.py

Saída: resumo PASSED/FAILED/SKIPPED dos testes reais. Nenhum segredo é
impresso; o script apenas repassa variáveis ao pytest.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = Path.home() / ".zia" / "b4.env"
REDIS_ENV_FILE = Path.home() / ".zia" / "redis.env"
TESTS = (
    "tests/test_aws_kms_integration.py",
    "tests/test_b4_real_integrations.py",
    "tests/test_b4_user_data_stream.py",
    "tests/test_redis_real_service.py",
    "tests/test_b4_distributed_rate_limit.py",
)


def _load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip()
    return values


def main() -> int:
    if not ENV_FILE.exists():
        print(
            f"BLOQUEADO: {ENV_FILE} ausente. Rode .engineering/import_b4_credentials.py "
            "com o arquivo de credenciais antes."
        )
        return 2

    env = os.environ.copy()
    env.update(_load_env(ENV_FILE))
    env.update(_load_env(REDIS_ENV_FILE))
    env["PYTHONPATH"] = f"{ROOT}:{ROOT / 'tests'}"
    env.pop("DATABASE_URL", None)
    env.setdefault("PATH", "/usr/lib/postgresql/16/bin:" + env.get("PATH", ""))
    command = [sys.executable, "-m", "pytest", "-q", "-rs", *TESTS]
    print("executando:", " ".join(command))
    completed = subprocess.run(command, cwd=ROOT, env=env)
    print("resultado_real=", "PASSED" if completed.returncode == 0 else "FAILED")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())

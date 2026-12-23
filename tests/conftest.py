"""Test bootstrap: load the Sandbox Redis test URL when configured.

`ZIA_REDIS_TEST_URL` is the exact variable read by `tests/test_redis_real_service.py`
and the B4 rate-limit tests. The app itself uses `REDIS_URL`; the test suite uses
a dedicated database (default `/15`) so test keys never touch app data.

If `~/.zia/redis.env` exists (created by `scripts/sandbox/redis_test_env.sh`),
its exported `ZIA_REDIS_TEST_URL` is loaded before test collection. Without the
file or variable the Redis tests stay explicitly SKIPPED. `ZIA_REDIS_DISABLE=1`
forces the skip path (used to prove that skipped tests are reported as SKIPPED).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_ENV_FILE = Path.home() / ".zia" / "redis.env"
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)\s*=\s*(.*)\s*$")


def _load_redis_env() -> None:
    if os.getenv("ZIA_REDIS_DISABLE", "") == "1":
        os.environ.pop("ZIA_REDIS_TEST_URL", None)
        return
    if os.getenv("ZIA_REDIS_TEST_URL", "").strip() or not _ENV_FILE.is_file():
        return
    for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _LINE.match(line)
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip().strip("'\"")
        if name == "ZIA_REDIS_TEST_URL" and value:
            os.environ[name] = value


_load_redis_env()

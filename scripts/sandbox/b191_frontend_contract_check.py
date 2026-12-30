"""B19.1 — contrato frontend/backend.

Extrai as chamadas HTTP/WS do `web/app.js` e confere cada uma contra as rotas
do OpenAPI da app real (factory padrão, SQLite temporário) e contra a
allowlist do proxy nginx (`deploy/nginx.conf` e `deploy/frontend-nginx.conf`).
Saída: docs/evidence/b191/frontend_contract.json
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("SECRET_KEY", "b191-contract-" + "c" * 32)
os.environ["LIVE_TRADING_ENABLED"] = "false"
tmp = Path(tempfile.mkdtemp(prefix="b191-contract-"))
os.environ["DATABASE_URL"] = f"sqlite:///{tmp / 'zia.db'}"

from fastapi.testclient import TestClient  # noqa: E402

from api.application import create_app  # noqa: E402
from config.settings import Settings  # noqa: E402

CALL = re.compile(r"""(?:\bfetch|\bapi)\(\s*([`"'])([^`"'$]+)""")
CALL_TPL = re.compile(r"""(?:\bfetch|\bapi)\(\s*`([^`]+)`""")
WS = re.compile(r"""new WebSocket\(`([^`]+)`\)""")


def frontend_endpoints() -> set[str]:
    src = (ROOT / "web/app.js").read_text(encoding="utf-8")
    paths: set[str] = set()
    for _, raw in CALL.findall(src) + [(None, t) for t in CALL_TPL.findall(src)]:
        if "location.host" in raw:
            continue
        path = raw.split("?", 1)[0].split("${", 1)[0]
        if path.startswith("/"):
            paths.add(path)
    for raw in WS.findall(src):
        tail = raw.split("location.host}", 1)[-1]
        if tail.startswith("/"):
            paths.add(tail.split("?", 1)[0])
    return paths


def explicit_prefixes(path: Path) -> list[str]:
    return re.findall(r"location\s+(?:=|\^~)?\s*(/[\w/.-]*/?)\s*\{", path.read_text(encoding="utf-8"))


def allowed(path: Path, url: str, pattern: re.Pattern | None) -> bool:
    if pattern and pattern.match(url):
        return True
    return any(prefix != "/" and (url == prefix or url.startswith(prefix)) for prefix in explicit_prefixes(path))


def nginx_allowlist(path: Path) -> re.Pattern | None:
    text = path.read_text(encoding="utf-8")
    match = re.search(r"location ~ \^/\(" + r"([^)]*)\)", text)
    return re.compile(r"^/(" + match.group(1) + r")(/|$)") if match else None



def main():
    app = create_app(Settings())
    with TestClient(app) as client:
        routes = client.get("/openapi.json").json()["paths"]
    nginx = nginx_allowlist(ROOT / "deploy/nginx.conf")
    frontend = nginx_allowlist(ROOT / "deploy/frontend-nginx.conf")
    result = []
    for path in sorted(frontend_endpoints()):
        key = path.rstrip("/") or "/"
        api_match = [p for p in routes if key == p or p.startswith(key + "/")]
        result.append({
            "frontend_path": path,
            "api_routes": sorted(api_match)[:6],
            "api_match": bool(api_match),
            "nginx_allowlist": allowed(ROOT / "deploy/nginx.conf", path, nginx),
            "frontend_nginx_allowlist": allowed(ROOT / "deploy/frontend-nginx.conf", path, frontend),
        })
    report = {
        "total_frontend_paths": len(result),
        "api_matched": sum(r["api_match"] for r in result),
        "unmatched": [r["frontend_path"] for r in result if not r["api_match"]],
        "not_in_nginx_allowlist": [r["frontend_path"] for r in result if not r["nginx_allowlist"]],
        "not_in_frontend_nginx_allowlist": [r["frontend_path"] for r in result if not r["frontend_nginx_allowlist"]],
        "paths": result,
        "api_route_count": len(routes),
    }
    out = ROOT / "docs/evidence/b191"
    out.mkdir(parents=True, exist_ok=True)
    (out / "frontend_contract.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print("frontend paths:", report["total_frontend_paths"], "api matched:", report["api_matched"])
    print("unmatched:", report["unmatched"])
    print("not in nginx allowlist:", report["not_in_nginx_allowlist"])
    print("not in frontend nginx allowlist:", report["not_in_frontend_nginx_allowlist"])


if __name__ == "__main__":
    main()

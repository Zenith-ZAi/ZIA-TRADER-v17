#!/usr/bin/env python3
"""B19.2: garante que todo caminho de API usado pelo painel React existe no FastAPI.

Sem dependências (roda no job `frontend` do CI com python3 puro):
1. Rotas do backend: decoradores @app/@router em api/ e main.py + prefixos de APIRouter.
2. Caminhos do frontend: strings literais '/...' em frontend/src (inclui template literals).
Sai com código 1 se algum caminho do frontend não casar com uma rota (ou prefixo de WS).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")

DECORATOR = re.compile(r"@(?P<obj>\w+)\.(?P<method>" + "|".join(HTTP_METHODS + ("websocket",)) + r")\(\s*[\"'](?P<path>[^\"']*)[\"']")
PREFIX = re.compile(r"(?P<obj>\w+)\s*=\s*APIRouter\((?P<args>[^)]*)\)")
PREFIX_ARG = re.compile(r"prefix\s*=\s*[\"'](?P<prefix>[^\"']*)[\"']")
PREFIX_KW = re.compile(r"prefix\s*=\s*[^,)]+")

FRONT_STRING = re.compile(r"[\"'`](?P<path>/[A-Za-z0-9_\-./{}$:]*)[\"'`]")


def backend_routes() -> tuple[set[str], set[str]]:
    http, ws = set(), set()
    files = [ROOT / "main.py", *(ROOT / "api").rglob("*.py")]
    for path in files:
        text = path.read_text(encoding="utf-8")
        prefixes: dict[str, str] = {}
        for match in PREFIX.finditer(text):
            arg = PREFIX_ARG.search(match.group("args"))
            if arg:
                prefixes[match.group("obj")] = arg.group("prefix")
            elif PREFIX_KW.search(match.group("args")):
                print(f"WARN {path.relative_to(ROOT)}: APIRouter com prefixo não literal", file=sys.stderr)
        for match in DECORATOR.finditer(text):
            prefix = prefixes.get(match.group("obj"), "")
            route = (prefix.rstrip("/") + "/" + match.group("path").lstrip("/")).rstrip("/") or "/"
            (ws if match.group("method") == "websocket" else http).add(route)
    return http, ws


def normalize(path: str) -> str:
    path = re.sub(r"\$\{[^}]*\}", "{p}", path)  # template literal interpolado
    path = re.sub(r"\{[^}]*\}", "{p}", path)    # path param
    return path.rstrip("/") or "/"


def matches(path: str, routes: set[str]) -> bool:
    target = normalize(path)
    return any(normalize(route) == target for route in routes)


def main() -> int:
    http, ws = backend_routes()
    src = ROOT / "frontend" / "src"
    calls: list[tuple[str, str, str]] = []
    for file in sorted(src.rglob("*.js*")):
        for line_no, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            # ${expr} em template literals -> {p} (evita perder parênteses internos)
            line = re.sub(r"\$\{[^}]*\}", "{p}", line)
            for match in FRONT_STRING.finditer(line):
                calls.append((str(file.relative_to(ROOT)), str(line_no), match.group("path")))
    # Considera apenas chamadas de API: um segmento literal e sem extensão de asset.
    api_calls = [c for c in calls if re.fullmatch(r"/[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-{}$:./]*)?", c[2])
                 and not c[2].endswith((".css", ".js", ".png", ".svg", ".ico", ".json"))]
    missing = []
    for file, line_no, path in api_calls:
        pool = ws if path.startswith("/ws/") else http
        if not matches(path, pool):
            missing.append((file, line_no, path))
    print(f"Rotas HTTP backend: {len(http)} · WebSocket: {len(ws)}")
    print(f"Caminhos de API no frontend: {len(api_calls)}")
    for item in api_calls:
        print(f"  ok {item[2]:<40} {item[0]}:{item[1]}")
    if missing:
        for file, line_no, path in missing:
            print(f"ERRO {file}:{line_no} caminho sem rota no backend: {path}", file=sys.stderr)
        return 1
    print("CONTRACT_OK: todos os caminhos do painel React existem no backend")
    return 0


if __name__ == "__main__":
    sys.exit(main())

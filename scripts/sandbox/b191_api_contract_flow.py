"""B19.1 — fluxo de contrato frontend/backend via proxy TLS local (stack Compose).

Usa apenas endpoints que o `web/app.js` consome, com as credenciais de
desenvolvimento do `docker-compose.yml` (sem segredos reais). Nenhum valor de
credencial é impresso; o relatório contém só códigos e chaves de resposta.
Recusa qualquer alvo fora de 127.0.0.1.
"""
from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def compose_env() -> dict:
    import re

    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    block = text.split("x-sandbox-env:", 1)[1].split("x-app-hardening:", 1)[0]
    return dict(re.findall(r"^\s{2}([A-Z_]+): \"?([^\"\n]*)\"?$", block, re.M))


def call(base: str, method: str, path: str, token: str | None = None, body: dict | None = None, form: bool = False):
    data = None
    if body is not None:
        data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if body is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded" if form else "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return exc.code, None


def ws_probe(host: str, token: str | None) -> str:
    """Handshake WS mínimo (sem lib externa) para provar autenticação do canal."""
    import base64
    import socket

    sock = socket.create_connection((host, 18443), timeout=10)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    stream = context.wrap_socket(sock, server_hostname="localhost")
    key = base64.b64encode(os.urandom(16)).decode()
    headers = [
        "GET /ws/dashboard HTTP/1.1", "Host: localhost", "Upgrade: websocket",
        "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13",
    ]
    if token:
        headers.append(f"Authorization: Bearer {token}")
    stream.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
    stream.settimeout(10)
    try:
        first = stream.recv(4096)
    except (ConnectionResetError, ssl.SSLError, socket.timeout) as exc:
        return f"closed:{type(exc).__name__}"
    status = first.split(b"\r\n", 1)[0].decode(errors="replace")
    if b"101" in first.split(b"\r\n", 1)[0]:
        try:  # token aceito: envia close frame (0x8) e lê a resposta
            stream.sendall(bytes([0x88, 0x80]) + os.urandom(4))
            second = stream.recv(4096)
            kind = "open_then_closed" if second else "open"
        except Exception as exc:  # noqa: BLE001
            kind = f"open_exc:{type(exc).__name__}"
        stream.close()
        return f"101 {kind}"
    stream.close()
    return status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="https://127.0.0.1:18443")
    parser.add_argument("--out", default=str(ROOT / "docs/evidence/b191/api_contract_flow.json"))
    args = parser.parse_args()
    if "127.0.0.1" not in args.base and "localhost" not in args.base:
        raise SystemExit("apenas alvo loopback")
    env = compose_env()
    username, password = env["AUTH_USERNAME"], env["AUTH_PASSWORD"]
    results: dict = {}

    def step(name, fn):
        started = time.perf_counter()
        try:
            results[name] = {"result": fn()}
        except Exception as exc:  # noqa: BLE001
            results[name] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        results[name]["ms"] = round((time.perf_counter() - started) * 1000)

    step("status_before_login", lambda: call(args.base, "GET", "/system/status")[0])
    step("order_without_token", lambda: call(args.base, "POST", "/order", body={})[0])
    step("login_bad_password", lambda: call(args.base, "POST", "/token", body={"username": username, "password": "wrong"}, form=True)[0])
    state: dict = {}

    def login():
        status, body = call(args.base, "POST", "/token", body={"username": username, "password": password}, form=True)
        state["token"] = (body or {}).get("access_token")
        state["me"] = call(args.base, "GET", "/users/me", state["token"])[1]
        return {"status": status, "has_token": bool(state["token"])}
    step("login_ok", login)
    tok = state.get("token")

    def me():
        status, body = call(args.base, "GET", "/users/me", tok)
        return {"status": status, "keys": sorted(body) if isinstance(body, dict) else None, "username": (body or {}).get("username")}
    step("users_me", me)
    step("bad_token_rejected", lambda: call(args.base, "GET", "/users/me", "invalid.token.value")[0])
    step("system_status", lambda: call(args.base, "GET", "/system/status", tok)[0])
    step("logs", lambda: call(args.base, "GET", "/logs", tok)[0])

    def market():
        status, body = call(args.base, "GET", "/market?symbol=BTCUSDT", tok)
        return {"status": status, "type": type(body).__name__}
    step("market", market)
    step("candles_catalog", lambda: call(args.base, "GET", "/market/candles/catalog?limit=100", tok)[0])
    step("order_paper_manual_disabled", lambda: call(args.base, "POST", "/order", tok, {"symbol": "BTC/USDT", "action": "buy", "quantity": 0.01, "price": 1000, "confidence": 0.9, "signal_validated": True})[0])
    step("ws_no_token", lambda: ws_probe("127.0.0.1", None))
    step("ws_with_token", lambda: ws_probe("127.0.0.1", tok))

    def logout():
        # Espelha web/app.js: em auth_mode != database o frontend descarta o token
        # local e não chama /auth/logout (JWT stateless por desenho).
        mode = (state.get("me") or {}).get("auth_mode")
        if mode == "database":
            return {"mode": mode, "logout": call(args.base, "POST", "/auth/logout", tok)[0]}
        status, body = call(args.base, "POST", "/auth/logout", tok)
        return {"mode": mode, "server_logout_when_called": status, "detail": (body or {}).get("detail"),
                "note": "frontend não chama logout em env mode; token expira no exp do JWT"}
    step("logout_semantics", logout)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(json.dumps({k: v.get("result", v.get("error")) for k, v in results.items()}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

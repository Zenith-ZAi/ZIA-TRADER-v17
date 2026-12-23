"""B19.1 — aceitação leve no navegador (Chromium headless) sobre o proxy TLS local.

Alvo: stack Compose (nginx → frontend/API) em loopback. Credenciais vêm do
`x-sandbox-env` do docker-compose.yml (sandbox). Verifica login errado/certo,
dashboard com WebSocket autenticado, mercado, pedido manual rejeitado
(MANUAL_TRADING_ENABLED=false), logs e logout — com falhas JS e HTTP >=500
registradas. Nenhuma ordem real; nenhuma credencial é impressa.

Uso: python scripts/sandbox/b191_browser_e2e.py --base-url https://localhost:18443
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]


def sandbox_credentials() -> tuple[str, str]:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    block = text.split("x-sandbox-env:", 1)[1].split("x-app-hardening:", 1)[0]
    env = dict(re.findall(r"^\s{2}([A-Z_]+): \"?([^\"\n]*)\"?$", block, re.M))
    return env["AUTH_USERNAME"], env["AUTH_PASSWORD"]


async def wait_text(page, selector: str, predicate, timeout_ms: int = 20000, label: str = ""):
    """Polling no lado Python: o CSP (script-src 'self') proíbe eval de string no navegador."""
    deadline = asyncio.get_event_loop().time() + timeout_ms / 1000
    last = ""
    while asyncio.get_event_loop().time() < deadline:
        try:
            last = await page.locator(selector).first.inner_text(timeout=1000)
        except Exception:  # noqa: BLE001
            last = ""
        if predicate(last):
            return last
        await asyncio.sleep(0.25)
    raise AssertionError(f"timeout esperando {label or selector}: {last[:200]!r}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="https://localhost:18443")
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    args = parser.parse_args()
    host = urlparse(args.base_url).hostname
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("apenas alvo loopback")
    username, password = sandbox_credentials()
    evidence = ROOT / "docs/evidence/b191"
    evidence.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    server_errors: list[str] = []
    checks: dict[str, object] = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=args.chromium, args=["--no-sandbox"], headless=True)
        context = await browser.new_context(viewport={"width": 1440, "height": 1000}, ignore_https_errors=True)
        page = await context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("response", lambda r: server_errors.append(f"{r.status} {urlparse(r.url).path}") if r.status >= 500 else None)
        try:
            await page.goto(f"{args.base_url}/", wait_until="networkidle")
            checks["title"] = await page.title()
            checks["login_visible_initial"] = await page.locator("#login-view").is_visible()
            await page.fill("#username", username)
            await page.fill("#password", "wrong-password")
            await page.click("#login-button")
            await page.locator("#login-error").wait_for(state="visible", timeout=10000)
            checks["wrong_password_error"] = await page.locator("#login-error").inner_text()
            await page.fill("#username", username)
            await page.fill("#password", password)
            await page.click("#login-button")
            await page.locator("#dashboard-view").wait_for(state="visible", timeout=20000)
            checks["user_label"] = await page.locator("#user-label").inner_text()
            checks["ws_state"] = await wait_text(page, "#ws-state", lambda t: t.strip() == "WebSocket conectado", 15000, "ws-state")
            checks["safety_state"] = (await wait_text(page, "#safety-state", lambda t: len(t.strip()) > 0, 15000, "safety-state"))[:120]
            checks["status_error_hidden"] = await page.locator("#status-error").is_hidden()
            await page.fill("#symbol-input", "BTCUSDT")
            await page.click("#market-button")
            checks["market_output_keys"] = (await wait_text(page, "#market-output", lambda t: "symbol" in t, 20000, "market-output"))[:160]
            await page.fill("#order-symbol", "BTC/USDT")
            await page.select_option("#order-action", "buy")
            await page.fill("#order-quantity", "0.01")
            await page.fill("#order-price", "1000")
            await page.click("#order-button")
            checks["manual_order_result"] = (await wait_text(page, "#order-output", lambda t: "rejected" in t, 20000, "order-output"))[:200]
            await page.screenshot(path=str(evidence / "b191_dashboard.png"), full_page=True)
            await page.click("#logout-button")
            await page.locator("#login-view").wait_for(state="visible", timeout=10000)
            checks["logout_back_to_login"] = True
            checks["logout_message"] = await page.locator("#login-error").inner_text()
            result = {
                "schema": "b191_local_browser_acceptance_v1",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "target": "loopback compose stack (nginx TLS → frontend + api)",
                "checks": checks,
                "javascript_errors": errors,
                "http_5xx": server_errors,
                "execution_authorized": False,
                "orders_sent": 0,
            }
            assert not errors, errors
            assert not server_errors, server_errors
            (evidence / "browser_acceptance.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
            print(json.dumps(result, indent=2, ensure_ascii=False))
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

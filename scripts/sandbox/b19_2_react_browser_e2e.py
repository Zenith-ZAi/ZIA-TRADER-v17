"""B19.2 — E2E leve do painel React (/app/) atrás do nginx TLS local.

Verifica: bundle servido em /app/, login errado e correto (username), status real
(/system/status), WS autenticado ("conectado"), barra de segurança, logout.
Erros JS e HTTP >= 500 são registrados; nenhuma credencial é impressa.

Uso: python scripts/sandbox/b19_2_react_browser_e2e.py --base-url https://localhost:18443
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]


def sandbox_credentials() -> tuple[str, str]:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    block = text.split("x-sandbox-env:", 1)[1].split("x-app-hardening:", 1)[0]
    env = dict(re.findall(r"^\s{2}([A-Z_]+): \"?([^\"\n]*)\"?$", block, re.M))
    return env["AUTH_USERNAME"], env["AUTH_PASSWORD"]


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="https://localhost:18443")
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    args = parser.parse_args()
    username, password = sandbox_credentials()

    js_errors: list[str] = []
    http_errors: list[str] = []
    result: dict = {"started_at": datetime.now(timezone.utc).isoformat(), "base_url": args.base_url}

    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=args.chromium, args=["--ignore-certificate-errors", "--no-sandbox"], headless=True)
        page = await browser.new_page(ignore_https_errors=True)
        page.on("pageerror", lambda exc: js_errors.append(str(exc)[:300]))
        expected: set[str] = set()  # falhas intencionais do roteiro (401 de senha errada, 503 do cofre em modo env)
        page.on("console", lambda msg: js_errors.append(msg.text[:300])
                if msg.type == "error" and not any(code in msg.text for code in ("401", "503")) else None)
        page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None)

        await page.goto(f"{args.base_url}/app/", wait_until="networkidle")
        result["title"] = await page.title()
        result["login_form"] = await page.locator("#username").count() == 1 and await page.locator("#password").count() == 1

        await page.fill("#username", username)
        await page.fill("#password", "senha-errada")
        await page.click("button[type=submit]")
        await page.wait_for_selector("[role=alert]", timeout=10000)
        result["wrong_password_message"] = (await page.locator("[role=alert]").first.inner_text()).strip()

        await page.fill("#password", password)
        await page.click("button[type=submit]")
        await page.wait_for_selector(".safety-bar", timeout=20000)
        # CSP bloqueia eval: polling no lado Python.
        ws_state = ""
        for _ in range(30):
            bar = await page.locator(".safety-bar").inner_text()
            if "WS=conectado" in bar:
                ws_state = "conectado"
                break
            await page.wait_for_timeout(500)
        result["safety_bar"] = await page.locator(".safety-bar").inner_text()
        result["ws_state"] = ws_state or result["safety_bar"]

        await page.wait_for_selector(".card-value", timeout=15000)
        cards = [await el.inner_text() for el in await page.locator(".card-value").all()]
        result["balance_cards"] = cards
        result["gates_line"] = (await page.locator(".content-section h3").nth(1).inner_text())
        result["credentials_panel"] = await page.locator("#exchanges").count() == 1
        result["credential_error_or_list"] = (await page.locator("#exchanges .error-message, #exchanges .no-exchanges").all_inner_texts())[:1]
        result["header_user"] = await page.locator(".header-user").inner_text()

        await page.screenshot(path=str(ROOT / "docs/evidence/b19_2/react_dashboard.png"), full_page=True)
        await page.click(".logout-button")
        await page.wait_for_selector("#username", timeout=10000)
        result["after_logout_login_visible"] = True
        result["session_token_cleared"] = await page.evaluate("() => sessionStorage.getItem('zia.authToken') === null")
        await browser.close()

    # 503 do cofre de credenciais é esperado em AUTH_MODE=env (database_auth_not_enabled).
    unexpected_5xx = [item for item in http_errors if "/exchange-credentials" not in item]
    result["js_errors"] = js_errors
    result["http_5xx"] = http_errors
    result["unexpected_5xx"] = unexpected_5xx
    checks = {
        "login_form": result["login_form"],
        "wrong_password_rejected": result["wrong_password_message"] == "Usuário ou senha inválidos",
        "ws_connected": result["ws_state"] == "conectado",
        "safety_live_false": "LIVE=false" in result["safety_bar"],
        "kill_true": "KILL=true" in result["safety_bar"],
        "real_cards": len(cards) == 4 and all(c != "—" for c in cards[:1]),
        "credentials_panel": result["credentials_panel"] and "database_auth_not_enabled" in (result["credential_error_or_list"] or [""])[0],
        "logout": result["after_logout_login_visible"] and result["session_token_cleared"],
        "no_js_errors": not js_errors,
        "no_unexpected_5xx": not unexpected_5xx,
    }
    result["checks"] = checks
    result["passed"] = all(checks.values())
    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    out = ROOT / "docs/evidence/b19_2/react_browser_acceptance.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("safety_bar", "balance_cards", "gates_line", "checks", "passed")}, indent=2, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

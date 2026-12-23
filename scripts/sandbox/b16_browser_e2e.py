"""B16 local Chromium acceptance check; demo credentials only, no orders/network APIs.

Run only with the explicitly configured local read-only demo backend:
  python scripts/sandbox/b16_browser_e2e.py --base-url http://127.0.0.1:8765
The script refuses non-loopback targets and any production environment.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright


ROOT = Path(__file__).resolve().parents[2]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--username", default="user")
    parser.add_argument("--password", default=os.environ.get("DEMO_USER_PASSWORD", ""))
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    args = parser.parse_args()
    if os.getenv("ENVIRONMENT") == "production" or urlparse(args.base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("Refusing non-local/production browser acceptance target")
    if not args.password:
        raise SystemExit("DEMO_USER_PASSWORD is required; no secrets are persisted in evidence")
    evidence = ROOT / "docs/evidence/b16"
    evidence.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    responses: list[str] = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=args.chromium, args=["--no-sandbox"], headless=True)
        page = await browser.new_page(viewport={"width": 1440, "height": 1100})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("response", lambda response: responses.append(f"{response.status} {urlparse(response.url).path}") if response.status >= 400 else None)
        try:
            await page.goto(f"{args.base_url}/ui", wait_until="networkidle")
            await page.fill("#username", args.username)
            await page.fill("#password", args.password)
            await page.click("#login-button")
            await page.locator("#history-chart .candle-bull, #history-chart .candle-bear").first.wait_for(timeout=20000)
            await page.wait_for_function("document.querySelectorAll('#history-chart .candle-bull, #history-chart .candle-bear').length === 100")
            first_rows = await page.locator("#history-visible-rows").inner_text()
            assert first_rows.replace(".", "") == "100", first_rows
            assert await page.locator("#history-body tr").count() == 10
            assert await page.locator("#history-older-button").is_enabled()
            assert "Binance" in await page.locator("#history-provenance").inner_text()
            assert "SHA-256" in await page.locator("#history-provenance").inner_text()
            await page.locator("#history-chart").screenshot(path=str(evidence / "binance_chart_100.png"))
            await page.click("#analyze-button")
            await page.locator("#analysis-summary").wait_for(state="visible", timeout=20000)
            assert await page.locator("#analysis-error").is_hidden()
            binance_action = await page.locator("#analysis-action").inner_text()
            assert binance_action == "HOLD"
            assert await page.locator("#analysis-status").inner_text() == "stale_data"
            assert await page.locator("#analysis-rows").inner_text() == "0"
            assert "janela de frescor" in await page.locator("#analysis-reasons").inner_text()
            await page.click("#history-older-button")
            await page.wait_for_function("document.querySelectorAll('#history-chart .candle-bull, #history-chart .candle-bear').length === 20")
            assert await page.locator("#history-visible-rows").inner_text() == "20"
            assert not await page.locator("#history-older-button").is_enabled()
            assert await page.locator("#analysis-summary").is_hidden()
            assert not await page.locator("#analyze-button").is_enabled()
            yahoo_option = page.locator("#history-dataset option").filter(has_text="Yahoo")
            await page.locator("#history-dataset").select_option(value=await yahoo_option.first.get_attribute("value"))
            assert await page.locator("#history-chart").locator(".candle-bull, .candle-bear").count() == 0
            assert await page.locator("#history-provenance").inner_text() == ""
            assert await page.locator("#history-visible-rows").inner_text() == "—"
            assert await page.locator("#analysis-summary").is_hidden()
            assert await page.locator("#analyze-button").is_disabled()
            await page.click("#history-load-button")
            await page.wait_for_function("document.querySelector('#history-provenance').textContent.includes('Yahoo Finance')")
            await page.wait_for_function("document.querySelector('#history-range').textContent.startsWith('Página mais recente') && document.querySelectorAll('#history-chart .candle-bull, #history-chart .candle-bear').length === 100")
            assert "Yahoo Finance" in await page.locator("#history-provenance").inner_text()
            assert "USD" in await page.locator("#chart-caption").inner_text()
            await page.click("#history-older-button")
            await page.wait_for_function("document.querySelector('#history-range').textContent.startsWith('Página mais antiga')")
            assert await page.locator("#history-visible-rows").inner_text() == "100"
            assert await page.locator("#history-older-button").is_enabled()
            await page.click("#analyze-button")
            await page.wait_for_function("['stale_data','insufficient_coverage'].includes(document.querySelector('#analysis-status').textContent)", timeout=20000)
            yahoo_action = await page.locator("#analysis-action").inner_text()
            assert yahoo_action == "HOLD"
            yahoo_status = await page.locator("#analysis-status").inner_text()
            assert await page.locator("#analysis-rows").inner_text() == "0"
            await page.locator("#history-title").scroll_into_view_if_needed()
            await page.screenshot(path=str(evidence / "history_authenticated_yahoo.png"), full_page=True)
            assert not errors, errors
            assert not responses, responses
            result = {"schema": "b16_local_browser_acceptance_v1", "timestamp": datetime.now(timezone.utc).isoformat(),
                      "target": "local_development_only", "first_page_rows": 100, "older_page_rows": 20,
                      "table_rows": 10, "binance_action": binance_action, "yahoo_action": yahoo_action,
                      "binance_status": "stale_data", "yahoo_status": yahoo_status,
                      "stale_history_context_is_not_directional": True,
                      "javascript_errors": errors, "failed_http_responses": responses,
                      "execution_authorized": False, "orders_sent": 0}
            (evidence / "browser_acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
            print(json.dumps(result, indent=2))
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

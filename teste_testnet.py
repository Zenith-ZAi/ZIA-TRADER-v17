"""Homologacao B2: smoke test de leitura e execucao na Binance Spot Testnet.

Escopo: apenas `https://testnet.binance.vision` (fundos virtuais). O script
recusa qualquer outro host e nunca imprime API key/secret.

Sequencia:
1. carrega credenciais do `.env` (python-dotenv);
2. valida que o endpoint e exclusivamente o da Testnet;
3. consulta `time()` do servidor;
4. lista saldos > 0 de USDT, BTC, ETH e BNB;
5. compra 0.001 BTC a mercado, espera 3s, vende 0.001 BTC a mercado;
6. imprime id/status das duas ordens e o saldo final em USDT.
"""
from __future__ import annotations

import os
import sys
import time
from decimal import Decimal
from urllib.parse import urlparse

from binance.spot import Spot
from dotenv import load_dotenv

# Apenas ambientes de fundos virtuais: Spot Testnet e Demo Trading.
# api.binance.com (producao) nunca e aceito.
ALLOWED_HOSTS = {"testnet.binance.vision", "demo-api.binance.com"}
SYMBOL = "BTCUSDT"
QUANTITY = "0.001"
WATCHED_ASSETS = ("USDT", "BTC", "ETH", "BNB")


class TestnetGuardError(RuntimeError):
    """Configuracao recusada: fora do escopo de testnet ou incompleta."""


def load_testnet_config() -> tuple[str, str, str]:
    load_dotenv(".env", override=False)
    api_key = (os.getenv("BINANCE_TESTNET_KEY") or "").strip()
    api_secret = (os.getenv("BINANCE_TESTNET_SECRET") or "").strip()
    base_url = (os.getenv("BINANCE_TESTNET_URL") or "").strip().rstrip("/")

    if not api_key or not api_secret:
        raise TestnetGuardError(
            "BINANCE_TESTNET_KEY e BINANCE_TESTNET_SECRET precisam existir no .env"
        )
    if not base_url:
        raise TestnetGuardError("BINANCE_TESTNET_URL ausente no .env")

    parsed = urlparse(base_url)
    if parsed.scheme != "https":
        raise TestnetGuardError("a URL da testnet precisa ser HTTPS")
    if parsed.hostname not in ALLOWED_HOSTS:
        raise TestnetGuardError(
            f"host recusado ({parsed.hostname}); este script so opera em "
            f"{sorted(ALLOWED_HOSTS)}"
        )
    if parsed.path not in {"", "/"}:
        base_url = f"{parsed.scheme}://{parsed.netloc}"
    return api_key, api_secret, base_url


def positive_balances(client: Spot) -> dict[str, Decimal]:
    account = client.account()
    result: dict[str, Decimal] = {}
    for entry in account.get("balances", []):
        asset = entry.get("asset")
        free = Decimal(str(entry.get("free", "0")))
        locked = Decimal(str(entry.get("locked", "0")))
        total = free + locked
        if asset in WATCHED_ASSETS and total > 0:
            result[asset] = total
    return result


def format_balances(balances: dict[str, Decimal]) -> str:
    if not balances:
        return "(nenhum saldo > 0 entre USDT, BTC, ETH, BNB)"
    return ", ".join(f"{asset}={value.normalize():f}" for asset, value in balances.items())


def summarize_order(label: str, response: dict) -> str:
    return (
        f"{label}: orderId={response.get('orderId')} "
        f"status={response.get('status')} "
        f"executedQty={response.get('executedQty')} "
        f"quoteQty={response.get('cummulativeQuoteQty')}"
    )


def main() -> int:
    try:
        api_key, api_secret, base_url = load_testnet_config()
    except TestnetGuardError as exc:
        print(f"[ERRO] {exc}")
        return 2

    print(f"[0] endpoint autorizado: {base_url} (fundos virtuais de demo/testnet)")

    client = Spot(api_key=api_key, api_secret=api_secret, base_url=base_url)

    try:
        server = client.time()
        print(f"[1] time() ok: serverTime={server.get('serverTime')}")

        before = positive_balances(client)
        print(f"[2] saldos iniciais > 0: {format_balances(before)}")

        if before.get("BTC", Decimal("0")) < Decimal(QUANTITY):
            print(
                f"[ERRO] BTC insuficiente para o teste: "
                f"disponivel={before.get('BTC', Decimal('0'))} necessario={QUANTITY}"
            )
            return 3

        buy = client.new_order(
            symbol=SYMBOL, side="BUY", type="MARKET", quantity=QUANTITY
        )
        print("[3] " + summarize_order("COMPRA", buy))

        time.sleep(3)

        sell = client.new_order(
            symbol=SYMBOL, side="SELL", type="MARKET", quantity=QUANTITY
        )
        print("[4] " + summarize_order("VENDA", sell))

        after = positive_balances(client)
        print(f"[5] saldo final em USDT: {after.get('USDT', Decimal('0'))}")
        print(f"[6] saldos finais > 0: {format_balances(after)}")

        buy_status = str(buy.get("status", "")).upper()
        sell_status = str(sell.get("status", "")).upper()
        ok = buy_status in {"FILLED", "PARTIALLY_FILLED"} and sell_status in {
            "FILLED",
            "PARTIALLY_FILLED",
        }
        print(f"[7] resultado: {'APROVADO' if ok else 'REVISAR'} "
              f"(compra={buy_status}, venda={sell_status})")
        return 0 if ok else 4
    except Exception as exc:  # noqa: BLE001 - mensagem sem credencial
        print(f"[ERRO] falha na execucao: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

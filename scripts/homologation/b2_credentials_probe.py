#!/usr/bin/env python3
"""Homologacao B2: prova que a credencial de exchange resolve pelo caminho do
codigo (security.exchange_credentials) e que a chave e aceita pela Spot Testnet.

Somente leitura: ticker publico + saldo privado. Nenhuma ordem e enviada.
Nunca imprime chave, segredo ou saldo nominal.

Uso:
    source .venv/bin/activate && python scripts/homologation/b2_credentials_probe.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from security.exchange_credentials import (  # noqa: E402
    ExchangeCredentialsUnavailable,
    describe_exchange_credentials,
    resolve_exchange_credentials,
)

ALLOWED_HOST = "testnet.binance.vision"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def load_env() -> dict[str, str]:
    values: dict[str, str] = {}
    env_file = ROOT / ".env"
    if not env_file.exists():
        sys.exit("ERRO: .env ausente")
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def settings_for(env: dict[str, str], **overrides) -> SimpleNamespace:
    base = dict(
        ENVIRONMENT="development",
        EXCHANGE_CREDENTIAL_SOURCE="environment",
        CREDENTIAL_VAULT_BACKEND="none",
        BINANCE_API_KEY=env.get("BINANCE_TESTNET_KEY"),
        BINANCE_SECRET_KEY=env.get("BINANCE_TESTNET_SECRET"),
        BINANCE_TESTNET_URL=env.get("BINANCE_TESTNET_URL"),
        EXCHANGE_CREDENTIAL_PROVIDER="binance",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


async def probe_exchange(env: dict[str, str], credentials) -> None:
    import ccxt.async_support as ccxt_async

    host = (env.get("BINANCE_TESTNET_URL") or "").rstrip("/")
    check("endpoint restrito a Spot Testnet", ALLOWED_HOST in host, host)

    exchange = ccxt_async.binance({
        "apiKey": credentials.api_key,
        "secret": credentials.secret_key,
        "enableRateLimit": True,
        "options": {"defaultType": "spot"},
    })
    exchange.set_sandbox_mode(True)
    try:
        ticker = await exchange.fetch_ticker("BTC/USDT")
        check("ticker publico BTC/USDT", bool(ticker.get("last")), f"last={ticker.get('last')}")

        balance = await exchange.fetch_balance()
        total = balance.get("total") or {}
        non_zero = sorted(sym for sym, qty in total.items() if isinstance(qty, (int, float)) and qty > 0)
        sample = ", ".join(non_zero[:6]) + ("..." if len(non_zero) > 6 else "")
        check("saldo privado autenticado", True, f"ativos>0={len(non_zero)} [{sample}]")
    finally:
        await exchange.close()


def main() -> int:
    env = load_env()
    if not env.get("BINANCE_TESTNET_KEY") or not env.get("BINANCE_TESTNET_SECRET"):
        sys.exit("ERRO: credenciais de testnet ausentes no .env")

    settings = settings_for(env)

    credentials = resolve_exchange_credentials(settings)
    check("credencial resolvida pelo codigo (B2)", credentials is not None)
    assert credentials is not None
    check("origem declarada como environment", credentials.source == "environment", credentials.source)
    check(
        "par de chaves completo",
        len(credentials.api_key) == 64 and len(credentials.secret_key) == 64,
    )
    check(
        "repr sem segredo",
        "api_key=" not in repr(credentials) and credentials.api_key not in repr(credentials),
    )
    described = describe_exchange_credentials(settings)
    check("diagnostico sem valores", "api_key" not in described, str(sorted(described)))

    try:
        resolve_exchange_credentials(settings_for(env, ENVIRONMENT="production"))
        check("producao recusa credencial via ambiente", False, "resolucao nao falhou")
    except ExchangeCredentialsUnavailable:
        check("producao recusa credencial via ambiente", True)

    # Cofre configurado + origem `auto`: nunca cai para ambiente (fail-closed).
    try:
        resolve_exchange_credentials(
            settings_for(env, CREDENTIAL_VAULT_BACKEND="aws-kms", EXCHANGE_CREDENTIAL_SOURCE="auto")
        )
        check("cofre configurado nao cai para ambiente", False, "resolucao nao falhou")
    except ExchangeCredentialsUnavailable:
        check("cofre configurado nao cai para ambiente", True)

    # Override explicito `environment` continua proibido em producao.
    try:
        resolve_exchange_credentials(
            settings_for(
                env,
                ENVIRONMENT="production",
                CREDENTIAL_VAULT_BACKEND="aws-kms",
                EXCHANGE_CREDENTIAL_SOURCE="environment",
            )
        )
        check("override de ambiente barrado em producao", False, "resolucao nao falhou")
    except ExchangeCredentialsUnavailable:
        check("override de ambiente barrado em producao", True)

    asyncio.run(probe_exchange(env, credentials))

    print()
    if FAILURES:
        print(f"RESULTADO: FALHOU ({len(FAILURES)} verificacoes) -> {', '.join(FAILURES)}")
        return 1
    print("RESULTADO: APROVADO — credencial B2 aceita pela Spot Testnet (sem ordens)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

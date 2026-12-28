"""Teste de conexão Binance Spot Testnet (somente leitura).

Lê credenciais do `.env` (python-dotenv), consulta o horário do servidor e os
saldos virtuais (USDT/BTC). Nenhum segredo é impresso. Sem ordens, sem saques.
Uso: .venv/bin/python scripts/sandbox/teste_conexao.py
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from urllib.parse import urlencode

import httpx
from dotenv import load_dotenv

load_dotenv(".env")

BASE = os.environ.get("BINANCE_TESTNET_URL", "https://testnet.binance.vision/api").rstrip("/")
KEY = os.environ.get("BINANCE_TESTNET_KEY", "")
SECRET = os.environ.get("BINANCE_TESTNET_SECRET", "")

if not KEY or not SECRET:
    raise SystemExit("BINANCE_TESTNET_KEY/SECRET ausentes no .env")

with httpx.Client(base_url=BASE, timeout=15) as client:
    t0 = time.time()
    server = client.get("/v3/time").json()
    skew_ms = server["serverTime"] - int(t0 * 1000)
    print(f"Servidor Testnet: {BASE}")
    print(f"serverTime={server['serverTime']}  desvio local={skew_ms} ms")

    query = urlencode({"timestamp": server["serverTime"], "recvWindow": 10000})
    signature = hmac.new(SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
    resp = client.get(f"/v3/account?{query}&signature={signature}", headers={"X-MBX-APIKEY": KEY})
    print(f"GET /v3/account -> HTTP {resp.status_code}")
    resp.raise_for_status()
    account = resp.json()

    perms = account.get("permissions", [])
    restrictions = account.get("accountPermissions", [])
    print(f"canTrade={account.get('canTrade')} canWithdraw={account.get('canWithdraw')} "
          f"canDeposit={account.get('canDeposit')} accountType={account.get('accountType')}")
    print(f"permissions={perms} accountPermissions={restrictions}")
    print("Saldos virtuais:")
    for bal in account.get("balances", []):
        free, locked = float(bal["free"]), float(bal["locked"])
        if free or locked:
            print(f"  {bal['asset']:<6} livre={free} bloqueado={locked}")
    if not any(float(b["free"]) or float(b["locked"]) for b in account.get("balances", [])):
        print("  (todos os saldos zerados)")
    print("OK: conexão autenticada com a Testnet (somente leitura).")

#!/usr/bin/env python3
"""Importa BINANCE_TESTNET_* de um arquivo de credenciais para o .env do projeto.

Nunca imprime valores. Grava com permissao 600 e valida o host da URL.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_HOSTS = {"testnet.binance.vision"}
FORBIDDEN_HOSTS = {"api.binance.com", "api1.binance.com", "api2.binance.com",
                   "api3.binance.com", "api4.binance.com", "demo-api.binance.com"}
FIELDS = ("BINANCE_TESTNET_KEY", "BINANCE_TESTNET_SECRET", "BINANCE_TESTNET_URL")
PATTERN = re.compile(r'^\s*(BINANCE_TESTNET_[A-Z]+)\s*=\s*"?([^"\s]+)"?\s*$')

src = Path(sys.argv[1])
env_path = Path("/home/ubuntu/zia/.env")

values: dict[str, str] = {}
for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
    m = PATTERN.match(line)
    if m:
        values[m.group(1)] = m.group(2).strip()

missing = [f for f in FIELDS if f not in values]
if missing:
    sys.exit(f"ERRO: campos ausentes no arquivo: {', '.join(missing)}")

host = (urlparse(values["BINANCE_TESTNET_URL"]).hostname or "").lower()
if host in FORBIDDEN_HOSTS or host not in ALLOWED_HOSTS:
    sys.exit(f"ERRO: host nao permitido para Spot Testnet: {host!r}")
if not values["BINANCE_TESTNET_URL"].startswith("https://"):
    sys.exit("ERRO: URL precisa ser https")
if len(values["BINANCE_TESTNET_KEY"]) < 20 or len(values["BINANCE_TESTNET_SECRET"]) < 20:
    sys.exit("ERRO: chave/segredo com tamanho inesperado")

if env_path.exists():
    backup = env_path.with_suffix(f".bak-{datetime.now():%Y%m%d%H%M%S}")
    shutil.copy2(env_path, backup)
    os.chmod(backup, 0o600)
    print(f"backup: {backup.name}")

content = (
    "# Credenciais de Spot Testnet (nao versionar). Gerado por .engineering/import_testnet_env.py\n"
    f"BINANCE_TESTNET_KEY={values['BINANCE_TESTNET_KEY']}\n"
    f"BINANCE_TESTNET_SECRET={values['BINANCE_TESTNET_SECRET']}\n"
    f"BINANCE_TESTNET_URL={values['BINANCE_TESTNET_URL']}\n"
)
env_path.write_text(content, encoding="utf-8")
os.chmod(env_path, 0o600)

print(f"gravado: {env_path} (modo 600)")
print(f"host: {host} | key_len={len(values['BINANCE_TESTNET_KEY'])} "
      f"secret_len={len(values['BINANCE_TESTNET_SECRET'])}")

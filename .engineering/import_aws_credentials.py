#!/usr/bin/env python3
"""Carrega credenciais AWS (e o CMK do B3) do arquivo anexado.

Escreve ~/.aws/credentials + ~/.aws/config e um env privado fora do repositorio.
Nunca imprime chave, segredo ou token; o key id do KMS e impresso mascarado.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

REQUIRED = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION")
OPTIONAL = ("AWS_SESSION_TOKEN", "ZIA_AWS_KMS_KEY_ID")
PATTERN = re.compile(r'^\s*([A-Z][A-Z0-9_]+)\s*=\s*"?([^"\s]+)"?\s*$')

src = Path(sys.argv[1])
values: dict[str, str] = {}
for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
    m = PATTERN.match(line)
    if m:
        values[m.group(1)] = m.group(2).strip()

missing = [f for f in REQUIRED if f not in values]
if missing:
    sys.exit(f"ERRO: campos ausentes: {', '.join(missing)}")

aws_dir = Path.home() / ".aws"
aws_dir.mkdir(parents=True, exist_ok=True)
os.chmod(aws_dir, 0o700)

region = values["AWS_REGION"]
creds = (
    "[default]\n"
    f"aws_access_key_id = {values['AWS_ACCESS_KEY_ID']}\n"
    f"aws_secret_access_key = {values['AWS_SECRET_ACCESS_KEY']}\n"
)
if values.get("AWS_SESSION_TOKEN"):
    creds += f"aws_session_token = {values['AWS_SESSION_TOKEN']}\n"
cred_path = aws_dir / "credentials"
cred_path.write_text(creds, encoding="utf-8")
os.chmod(cred_path, 0o600)

conf_path = aws_dir / "config"
conf_path.write_text(f"[default]\nregion = {region}\noutput = json\n", encoding="utf-8")
os.chmod(conf_path, 0o600)

env_dir = Path.home() / ".zia"
env_dir.mkdir(exist_ok=True)
os.chmod(env_dir, 0o700)
env_path = env_dir / "aws-kms.env"
env_lines = [f"{f}={values[f]}" for f in REQUIRED + OPTIONAL if values.get(f)]
env_path.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
os.chmod(env_path, 0o600)


def mask(value: str) -> str:
    return f"{value[:8]}…{value[-4:]}" if len(value) > 14 else "***"


print(f"credentials: {cred_path} (600, perfil default)")
print(f"config: {conf_path} (600, region={region})")
print(f"env: {env_path} (600)")
print(f"token_temporario={bool(values.get('AWS_SESSION_TOKEN'))}")
if values.get("ZIA_AWS_KMS_KEY_ID"):
    print(f"kms_key_id={mask(values['ZIA_AWS_KMS_KEY_ID'])}")
else:
    print("kms_key_id=AUSENTE")

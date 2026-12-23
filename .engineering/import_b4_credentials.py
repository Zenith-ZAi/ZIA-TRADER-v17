#!/usr/bin/env python3
"""Importa credenciais reais da B4 (AWS KMS + Binance Testnet) de um arquivo.

Uso:
    python .engineering/import_b4_credentials.py /caminho/aws.txt /caminho/binance.txt

Formato aceito (uma variável por linha, `=` ou `:`):
    AWS_ACCESS_KEY_ID=...
    AWS_SECRET_ACCESS_KEY=...
    AWS_REGION=us-east-2
    AWS_SESSION_TOKEN=...            # opcional
    ZIA_AWS_KMS_KEY_ID=arn:aws:kms:us-east-2:034926093592:key/68854ab3-...
    BINANCE_TESTNET_KEY=...
    BINANCE_TESTNET_SECRET=...
    # alternativos: BINANCE_API_KEY / BINANCE_SECRET_KEY

Escreve `~/.aws/credentials` (600), `~/.aws/config` (600) e `~/.zia/b4.env`
(600). Nunca imprime chave, segredo ou token: apenas o key id mascarado e o
resultado das sondas (STS, KMS DescribeKey e Binance testnet /account).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

REQUIRED_AWS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION")
OPTIONAL_AWS = ("AWS_SESSION_TOKEN", "ZIA_AWS_KMS_KEY_ID")
BINANCE_KEYS = (
    ("BINANCE_TESTNET_KEY", "BINANCE_TESTNET_SECRET"),
    ("BINANCE_API_KEY", "BINANCE_SECRET_KEY"),
)
PATTERN = re.compile(r"^\s*([A-Z][A-Z0-9_]+)\s*[=:]\s*\"?([^\"\s#]+)\"?")


def _mask(value: str) -> str:
    return f"{value[:8]}…{value[-4:]}" if len(value) > 14 else "***"


def _parse(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = PATTERN.match(line)
        if match:
            values[match.group(1)] = match.group(2).strip()
    return values


def _write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)


def main() -> int:
    if len(sys.argv) < 2:
        print("uso: python .engineering/import_b4_credentials.py <arquivo> [arquivo...]")
        return 2
    values: dict[str, str] = {}
    for raw in sys.argv[1:]:
        source = Path(raw)
        if not source.exists():
            print(f"ERRO: arquivo não encontrado: {source}")
            return 2
        values.update(_parse(source))
    missing = [name for name in REQUIRED_AWS if not values.get(name)]
    if missing:
        print(f"ERRO: campos AWS ausentes: {', '.join(missing)}")
        return 2
    binance = next(
        ((k, s) for k, s in BINANCE_KEYS if values.get(k) and values.get(s)), None
    )
    if binance is None:
        print("AVISO: chaves da Binance Testnet ausentes; testes de exchange ficarão SKIPPED")

    region = values["AWS_REGION"]
    home = Path.home()
    aws_dir = home / ".aws"
    aws_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(aws_dir, 0o700)

    credentials = (
        "[default]\n"
        f"aws_access_key_id = {values['AWS_ACCESS_KEY_ID']}\n"
        f"aws_secret_access_key = {values['AWS_SECRET_ACCESS_KEY']}\n"
    )
    if values.get("AWS_SESSION_TOKEN"):
        credentials += f"aws_session_token = {values['AWS_SESSION_TOKEN']}\n"
    _write_private(aws_dir / "credentials", credentials)
    _write_private(aws_dir / "config", f"[default]\nregion = {region}\noutput = json\n")

    exported = [f"{name}={values[name]}" for name in REQUIRED_AWS + OPTIONAL_AWS if values.get(name)]
    if binance:
        exported += [f"{binance[0]}={values[binance[0]]}", f"{binance[1]}={values[binance[1]]}"]
    _write_private(home / ".zia" / "b4.env", "\n".join(exported) + "\n")
    os.chmod(home / ".zia", 0o700)

    print(f"credentials: {aws_dir / 'credentials'} (600)")
    print(f"env: {home / '.zia' / 'b4.env'} (600)")
    print(f"token_temporario={bool(values.get('AWS_SESSION_TOKEN'))}")
    key_id = values.get("ZIA_AWS_KMS_KEY_ID")
    print(f"kms_key_id={_mask(key_id) if key_id else 'AUSENTE'}")
    print(f"binance_testnet={'presente' if binance else 'AUSENTE'}")

    # Live probes (no secret is printed).
    try:
        import boto3

        identity = boto3.client("sts", region_name=region).get_caller_identity()
        print(f"sts=OK account={_mask(identity.get('Account',''))} arn={_mask(identity.get('Arn',''))}")
        if key_id:
            # A CMK pode estar em outra região que a credencial (B3); o ARN é a
            # fonte de verdade, como em AwsKmsClient.region_from_key_arn.
            kms_region = region
            if key_id.startswith("arn:aws:kms:"):
                kms_region = key_id.split(":")[3]
            print(f"aws_region={region} kms_region={kms_region}")
            described = boto3.client("kms", region_name=kms_region).describe_key(KeyId=key_id)
            meta = described["KeyMetadata"]
            print(
                "kms=OK "
                f"enabled={meta.get('Enabled')} "
                f"key_usage={meta.get('KeyUsage')} "
                f"key_state={meta.get('KeyState')}"
            )
    except Exception as exc:  # noqa: BLE001 - report type only, never payload
        print(f"aws_probe=ERRO {type(exc).__name__}")
        return 1

    if binance:
        try:
            import hashlib
            import hmac
            import time
            import urllib.parse
            import urllib.request

            params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000}
            query = urllib.parse.urlencode(params)
            signature = hmac.new(
                values[binance[1]].encode(), query.encode(), hashlib.sha256
            ).hexdigest()
            url = (
                "https://testnet.binance.vision/api/v3/account?"
                f"{query}&signature={signature}"
            )
            request = urllib.request.Request(url, headers={"X-MBX-APIKEY": values[binance[0]]})
            with urllib.request.urlopen(request, timeout=10) as response:
                body = response.read()
            print(f"binance_testnet=OK http={response.status} bytes={len(body)}")
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "code", None)
            print(f"binance_testnet=ERRO {type(exc).__name__} http={status}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

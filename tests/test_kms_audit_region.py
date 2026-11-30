"""Regressão da homologação B3: região do KMS deve vir do ARN da chave.

O primeiro contato com a AWS real falhou com `NotFoundException` porque o arquivo
de credenciais trazia `AWS_REGION=us-east-1` e a CMK vivia em `us-east-2`.
Derivar a região do ARN evita mascarar `AccessDenied` como "chave inexistente".
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "homologation" / "aws_kms_audit.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("aws_kms_audit", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_region_extracted_from_cmk_arn():
    module = _load_module()
    arn = "arn:aws:kms:us-east-2:034926093592:key/68854ab3-c296-47b3-857a-4d0e11148227"
    assert module._region_from_arn(arn) == "us-east-2"


def test_alias_and_plain_id_have_no_region():
    module = _load_module()
    assert module._region_from_arn("alias/zia-vault") is None
    assert module._region_from_arn("68854ab3-c296-47b3-857a-4d0e11148227") is None
    assert module._region_from_arn("") is None


def test_non_kms_arn_is_not_treated_as_kms():
    module = _load_module()
    assert module._region_from_arn("arn:aws:s3:us-east-1:034926093592:bucket/x") is None

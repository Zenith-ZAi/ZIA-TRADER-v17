"""Regressão: a região do KMS precisa vir do ARN da CMK.

Bug real observado em 2026-12-03: `AWS_REGION=us-east-1` no ambiente e CMK em
`us-east-2` produziam `NotFoundException` em `Encrypt`, mesmo com key policy e IAM
policy corretas. O ARN é a fonte de verdade.
"""
from __future__ import annotations

import pytest

from security.kms_client import AwsKmsClient

ARN = "arn:aws:kms:us-east-2:034926093592:key/68854ab3-c296-47b3-857a-4d0e11148227"


def test_region_extraida_do_arn():
    assert AwsKmsClient.region_from_key_arn(ARN) == "us-east-2"


def test_region_ausente_para_key_id_simples():
    assert AwsKmsClient.region_from_key_arn("68854ab3-c296-47b3-857a-4d0e11148227") is None
    assert AwsKmsClient.region_from_key_arn("alias/zia-vault") is None
    assert AwsKmsClient.region_from_key_arn("") is None


def test_arn_tem_precedencia_sobre_regiao_passada():
    client = AwsKmsClient(ARN, region_name="us-east-1", client=object())
    assert client.region_name == "us-east-2"


def test_regiao_explicita_usada_quando_key_id_nao_e_arn():
    client = AwsKmsClient("68854ab3-c296-47b3-857a-4d0e11148227", region_name="sa-east-1", client=object())
    assert client.region_name == "sa-east-1"


def test_key_id_vazio_e_recusado():
    from security.credential_vault import VaultUnavailable

    with pytest.raises(VaultUnavailable):
        AwsKmsClient("   ")

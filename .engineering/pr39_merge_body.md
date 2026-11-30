Contratos de IA: RSI/schema v2/bundle fail-closed e regime OHLC preservados
Registry: register concorrente idempotente + advisory lock simetrico (activate, mark_rollback)
Engenharia: harness de sandbox, estado de execucao versionado e relatorios auditaveis
Seguranca: WS apenas por header Bearer; single-tenant explicito (B8); cofre fail-closed (B3)
B3: AWS KMS com KmsClient/EnvelopeVault, boto3 hash-pinned no lock e store duravel
    credential_ciphertext_v1 (migracao aditiva d4b8f1c7a2e5, downgrade bloqueado)
B2: credencial de exchange resolvida pelo cofre; ambiente apenas em desenvolvimento;
    producao/staging recusa credencial de ambiente e exige cofre no startup
Testes: 500 passed com PostgreSQL 16 real; 0 failed; 0 xfail
Fora de escopo: live trading, autonomia, multi-tenant, homologacao de exchange/KMS

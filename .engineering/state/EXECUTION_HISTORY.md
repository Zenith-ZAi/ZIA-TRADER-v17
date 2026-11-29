# Histórico de execução

| Timestamp | Label | HEAD | Testes | Próxima ação |
| --- | --- | --- | --- | --- |
| 2026-11-29T17:09:34.446104+00:00 | fase2-registry-concorrencia | `581b9c6a` | 440 passed, 1 warning in 35.05s | P0-1: WS auth por header Bearer, recusar ?token= |
| 2026-11-29T17:12:07.427343+00:00 | p0-ws-auth-header | `699ed0a9` | 444 passed, 1 warning in 34.84s | P0-3: teste negativo de isolamento cross-tenant |
| 2026-11-29T17:43:20.881587+00:00 | p0-3-isolamento-cross-tenant | `93a4f3f8` | 446 passed, 1 xfailed, 1 warning in 37.14s | B7: advisory lock simétrico em mark_rollback + teste de concorrência |
| 2026-11-29T18:00:42.215752+00:00 | b8-decidido-b7-b3 | `9f5c08f3` | 460 passed, 1 warning in 38.93s | B3: EnvelopeVault + KmsClient com FakeKms |
| 2026-11-29T18:21:46.188464+00:00 | unidade8-aws-kms | `82ee75b4` | 470 passed, 1 warning in 41.23s | - |

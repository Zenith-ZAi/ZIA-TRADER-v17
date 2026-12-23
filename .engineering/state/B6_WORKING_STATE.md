# B6 working state (2026-12-10, atualizado durante execução)

## FECHAMENTO FINAL (ler primeiro)

`PARTIALLY_COMPLETED`: engenharia/testes concluídos; **0/6** modelos reais
qualificados; nenhum artefato promovido; runtime continua com os três sintéticos
da B5. A execução final está em
`docs/evidence/b6_real_market_training.json` (run
`20261210T173325311397Z`): Transformer BTC val 0,5171/teste 0,5107, ETH
0,5012/0,4998; LSTM BTC 0,5042/0,4919, ETH 0,5098/0,4818; Ensemble BTC
0,4159/0,4002, ETH 0,4315/0,4554. Todos os retornos de teste negativos.

Suíte completa: **725 passed, 0 failed, 0 skipped**. Focados B6: 17 passed.
Reprodutibilidade: `docs/evidence/b6_reproducibility.json` (hashes/scaler/
métricas neurais idênticos; hash do Ensemble difere só pelo metadata
diagnóstico). Runtime: `docs/evidence/b6_runtime_check.json` PASSED, pesos
0,30/0,30/0,40. Relatórios finais:
`ENGINEERING_B6_IMPLEMENTATION_REPORT.md`,
`ENGINEERING_B6_MODEL_VALIDATION_REPORT.md`,
`ENGINEERING_B6_TEST_EVIDENCE.md`,
`ENGINEERING_B6_DATA_QUALITY_REPORT.md`,
`ENGINEERING_B6_BLOCKERS.md`.

## Prompt e diretriz

- Prompt completo em `/home/ubuntu/upload/B6-fase.txt`: auditoria inicial,
  dataset real autorizado, três pipelines, proveniência, purge/embargo,
  overfitting, scaler versionado, runtime, testes, relatórios B6, sem
  commit/push/deploy.
- Diretriz do usuário: Sandbox treina e testa lógica com dados sintéticos e
  reais; treinamento real de produção e teste ao vivo pertencem ao VPS.

## Auditoria

- `docs/ENGINEERING_B6_INITIAL_AUDIT.md` criado antes do código, com matriz de
  dependências e gaps.
- PostgreSQL 16 `accepting connections`; Redis `PONG`.
- Settings: live=false, kill=true, shadow=true, neural=false.
- HEAD `649a763`; sem commit/push/deploy.

## Dataset B1

- Manifesto: `data/manifests/binance_spot_1h_2022-01_2025-11.json`.
- Arquivos ausentes após reset; reidratados de `data.binance.vision`:
  94 ZIPs, 94 `.csv.gz`, 68.638 barras, 94 hashes ZIP + 94 hashes de dados
  comparados ao manifesto original, 0 divergências.
- BTCUSDT: 34.319 barras, 1 gap (`2023-03-24T13:00Z`), cobertura 0,999971,
  `dataset_sha256=ea0a3382086f8fba9d734a24073ebef0f7199cce1a4393691fbfdfeea6a10766`.
- ETHUSDT: 34.319 barras, 1 gap, cobertura 0,999971,
  `dataset_sha256=90a7afa552a1ab3788a54da03108f0303842cec51d533476c28085538fd17950`.
- Evidência: `docs/evidence/b6_data_quality.json`;
  relatório: `docs/ENGINEERING_B6_DATA_QUALITY_REPORT.md`.

## Código novo/alterado

- `learning/dataset_provenance.py`: loader/certificador B1, hash canônico,
  rejeita provider sintético, hash/linhas/gaps/cobertura/timezone/OHLCV/ordem.
- `learning/neural_training.py`: purge/embargo nas fronteiras, métricas de
  treino, overfitting (`max_directional_gap=0.20`, `max_mse_ratio=3.0`),
  `scaler_version`/`scaler_sha256`, proveniência, `production_eligible` real,
  `all_promoted`.
- `learning/ensemble_training.py`: purge/embargo, métricas train/val/test,
  overfitting por gap val-test, proveniência, scaler_version
  `not_applicable`, `production_eligible` real.
- `learning/b6_pipeline.py`: staging, `run_b6_training`, promoção atômica com
  backup/restauração de arquivos e rollback de registry.
- `scripts/homologation/b6_real_market_training.py`: harness real BTC/ETH,
  staging DB `data/b6_staging.db`, candidate dirs `models/b6_candidates/`,
  `--promote` só se todos passarem.
- `core/engine.py`: artefato `production_eligible=true` exige proveniência real,
  `dataset_manifest_sha256`, `scaler_version`/`scaler_sha256`.
- `ai/ensemble_model.py`: Ensemble produção exige proveniência real.
- `tests/test_b6_real_data_pipeline.py`: 10 testes (proveniência, tamper,
  sintético, ordem, purge, overfitting, promoção atômica/rollback).
- `tests/test_b6_neural_training.py`: 7 testes, incluindo rejeição de produção
  sem scaler versionado.

## Treinos reais executados

- Exploração BTCUSDT, 4 épocas, d_model=32/layer=1, LSTM 64/1:
  - Transformer: val dir 0,5152, teste 0,5119, net val -2,5442, teste -4,0716;
  - LSTM: val 0,5074, teste 0,5056, net val -2,3855, teste -2,7696;
  - ambos rejeitados, overfit=false.
- Smoke harness BTCUSDT 1 época: `PARTIALLY_COMPLETED`, neural REJECTED,
  ensemble REJECTED; nenhum artefato promovido.
- Full run concluída (job `job_tngVf8B5`): BTCUSDT+ETHUSDT, 8 épocas, seed
  42, JSON `docs/evidence/b6_real_market_training.json`; a execução final foi
  repetida depois da correção do diagnóstico do Ensemble. Candidatos em
  `models/b6_candidates/`; staging em `data/b6_staging.db`.

## Testes focados

- `tests/test_b6_neural_training.py` + `test_b6_real_data_pipeline.py`:
  14 passed antes de adicionar os 3 testes de promoção atômica.
- Rodar novamente após o full run e depois suíte completa (baseline 714).

## Pendências

1. Ler resultado do full run e métricas reais dos 3 modelos/símbolos.
2. Se todos passarem, rodar `--promote`; caso contrário, NÃO promover e
   declarar `PARTIALLY_COMPLETED` com blockers.
3. Criar `ENGINEERING_B6_IMPLEMENTATION_REPORT.md`,
   `ENGINEERING_B6_MODEL_VALIDATION_REPORT.md`,
   `ENGINEERING_B6_TEST_EVIDENCE.md`, `ENGINEERING_B6_BLOCKERS.md`.
4. Atualizar tracker/blockers/roadmap/audit com status real.
5. Rodar suíte completa, checar `git log -1` = `649a763`, `git diff --check`,
   nenhum segredo nos JSONs.
6. Responder em PT-BR com o que foi consolidado, métricas, bloqueios e links.

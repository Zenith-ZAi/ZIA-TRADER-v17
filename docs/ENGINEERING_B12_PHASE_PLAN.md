# ENGINEERING_B12_PHASE_PLAN

**Fase:** B12 — AI Core Training, Data Collection and Model Calibration  
**Data:** 2026-12-14  
**Ambiente:** Sandbox Manus `sandbox:root:SA6pCdyQFvRt3QNtDCcgH9`  
**Baseline:** B11 consolidada em engenharia/Testnet; produção `BLOCKED`.

## 1. Objetivo

Calibrar os modelos existentes, testar a confiança antes/depois da calibração,
validar a integração com votação e gates G1–G12 e preparar os artefatos que serão
levados para a VPS. A B12 não promove modelos, não habilita live/Mainnet e não
transforma métricas de probabilidade em alegação de lucro.

## 2. Sequência de subfases

| Subfase | Escopo | Status | Evidência |
| --- | --- | --- | --- |
| **B12.0** | Auditoria de datasets, artefatos ativos e lacunas de calibração | `COMPLETED` | `docs/evidence/b12_data_audit.json` |
| **B12.1** | Contrato de calibração pós-treino: temperature, isotonic, serialização e fail-closed | `COMPLETED` | `learning/calibration.py`, `ai/calibrated_ensemble.py` |
| **B12.2** | Calibração do Ensemble em BTCUSDT/ETHUSDT reais, split 60/20/20 com purge/embargo | `COMPLETED` (pesquisa) | `docs/evidence/b12_calibration_study.json` |
| **B12.3** | Efeito do limiar de confiança e custos simulados antes/depois da calibração | `COMPLETED` (pesquisa) | `docs/evidence/b12_confidence_threshold_study.json` |
| **B12.4** | Integração do Ensemble calibrado com `aggregate_model_votes`, G5 e avaliação completa G1–G12 | `COMPLETED` (pesquisa) | `docs/evidence/b12_calibrated_integration.json` |
| **B12.5** | Testes dedicados, regressão focada e reprodutibilidade | `COMPLETED` | `tests/test_b12_calibration.py`; 57 testes focados |
| **B12.6** | Preparação de artefatos, contratos e runbook para VPS | `PARTIAL` | `docs/ENGINEERING_B12_VPS_TRANSITION.md`; VPS ainda não provisionada |
| **B12.7** | Retreino neural real com probabilidades de 3 classes e qualificação OOS | `BLOCKED` | Transformer/LSTM atuais são sintéticos e regressão de retorno, não classificadores calibrados |
| **B12.8** | Promoção de modelo e autorização de produção | `BLOCKED` | Exige B12.7 + VPS + soak/load/backup + revisão humana |

## 3. Critérios de aceite da B12

A B12 é considerada concluída para pesquisa quando todos os itens abaixo forem
verdadeiros:

1. O dataset real é certificado pelo manifesto B1, com hash, UTC, cobertura e
   gaps auditados.
2. Treino, validação e teste são cronológicos e separados; purge e embargo
   cobrem o horizonte dos labels.
3. O calibrador é ajustado somente na validação; o teste não participa da
   escolha do método nem do threshold.
4. Brier, ECE, NLL, reliability curve, F1 e métricas econômicas com custo são
   reportados antes/depois da calibração.
5. A seleção de método e threshold é explicada e não é feita por resultado de
   teste.
6. O candidato é marcado `production_eligible=false`, não é registrado como
   ativo e não altera o runtime.
7. Votação e G5 reagem corretamente a confiança alta, baixa confiança,
   cobertura incompleta e desacordo; G4 bloqueia candidato não aprovado.
8. Testes dedicados e regressão focada passam; a regressão completa é executada
   no ambiente com PostgreSQL/Redis.
9. Nenhum commit, push, deploy, Mainnet ou ordem financeira real é executado.

## 4. Não objetivos

- Treino contínuo pesado, soak prolongado ou load test pesado no Sandbox.
- Promover Transformer/LSTM/Ensemble para produção.
- Declarar `production_eligible=true` por ter usado dados reais.
- Otimizar threshold no teste ou escolher o melhor resultado histórico.
- Substituir a qualificação operacional da VPS por métricas de Brier/ECE.
- Habilitar live trading, autonomia ou Mainnet.

## 5. Próxima sequência recomendada

1. **B12.6 — VPS shadow/paper:** provisionar host, copiar candidatos e
   calibradores, validar hashes, executar inferência sem ordens e medir latência.
2. **B12.7 — neural real:** criar alvo de classificação 3 classes para
   Transformer/LSTM, treinar em janela OOS e comparar com o Ensemble calibrado.
3. **B12.8 — qualificação operacional:** soak, load test, backup/restore,
   monitoramento de drift/calibração e revisão humana.
4. **B13 — decisão de promoção:** somente com evidência OOS consistente,
   `production_eligible` definido por qualificação independente e autorização
   explícita.

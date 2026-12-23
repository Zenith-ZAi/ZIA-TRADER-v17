# ENGINEERING_B6_INITIAL_AUDIT

Data: 2026-12-10 (UTC) · Sandbox Manus · Branch `master` · HEAD `649a763`.
Nenhum código foi alterado antes desta matriz.

## 1. Inventário auditado

| Área | Arquivo/artefato | Estado encontrado | Conclusão |
| --- | --- | --- | --- |
| Relatório B5 | `docs/ENGINEERING_B5_IMPLEMENTATION_REPORT.md` | B5 concluída em engenharia/Testnet; artefatos sintéticos ativos | Base preservada |
| Início B6 | `docs/ENGINEERING_B6_NEURAL_TRAINING_START.md` | Transformer/LSTM/Ensemble sintéticos, gates e runtime | Reaproveitar, não redesenhar |
| Dataset B1 | `data/manifests/binance_spot_1h_2022-01_2025-11.json` | Manifesto com 94 ZIPs, SHA-256, 2 símbolos, cobertura 0,999971 | Fonte autorizada identificada |
| Arquivos B1 | `data/raw/binance/spot/...` | Reidratados: 94 ZIPs, 68.638 barras, 94 hashes ZIP e 94 hashes de dados conferidos | PASSED |
| Fonte B1 | `data.binance.vision` | HTTP 200; ZIP de janeiro/2022 com 43.687 bytes | Acessível sem chave |
| Treino neural | `learning/neural_training.py` | Split 60/20/20; sem purge/embargo; sem métricas de treino; sem versão de scaler | Corrigir |
| Treino Ensemble | `learning/ensemble_training.py` | Split 60/20/20; métricas val/teste; sem proveniência/overfitting | Corrigir |
| Features | `ai/feature_pipeline.py` / `core/feature_pipeline.py` | Schema `ohlcv_features_v2`, 10 features causais | Reutilizar |
| Registry | `learning/model_registry.py` | Versões, hash de artefato/dataset, activate/rollback | Reutilizar |
| Carga neural | `core/engine.py` | Verifica manifesto, hash, scaler e registry ativo | Reutilizar |
| Carga Ensemble | `ai/ensemble_model.py` | Verifica schema, classes e registry ativo | Reutilizar |
| Testes | `tests/test_b6_neural_training.py` (6), `test_b6_synthetic_harness.py` | Cobertura sintética e de runtime | Ampliar para dados reais |
| Migrações | `migrations/versions/` até `b5a1c3e5f7d9` | Head B5 presente | Sem nova migração prevista |
| PostgreSQL | `pg_isready 127.0.0.1:5432` | `accepting connections` | PASSED |
| Redis | `redis-cli ping` | `PONG` | PASSED |
| Flags | Settings | live=false, kill=true, shadow=true, neural=false | Preservadas |

## 2. Dependências e bloqueios

| Dependência | Necessária para | Estado | Ação B6 |
| --- | --- | --- | --- |
| Arquivos OHLCV B1 | Treino real | REIDRATADO/PASSED | 94 ZIPs, 94 hashes de dados e 2 consolidados conferidos |
| Manifesto B1 | Proveniência/hash | PRESENTE | Validar provider, símbolo, timeframe, rows, gaps, hash canônico |
| Loader com proveniência | Data quality | AUSENTE | Implementar `learning/dataset_provenance.py` |
| Purge/embargo | Sem vazamento | AUSENTE | Aplicar `horizon` nas fronteiras de treino/validação |
| Métricas de treino | Overfitting | AUSENTE | Calcular treino, validação e teste |
| Versão de scaler | Reprodutibilidade | AUSENTE | Hash determinístico do scaler no manifesto |
| Staging de artefatos | Não ativar candidato reprovado | AUSENTE | Treinar em staging; promover só se os três passarem |
| PostgreSQL/Redis | Infraestrutura | PASSED | Registrar evidência; KMS não é exigido pelo treino |
| Dataset de mercado no CI | Testes | NÃO EMBUTIR | Fixtures pequenas com manifesto/hash; execução real separada |

## 3. Matriz de implementação

| Componente | Arquivo previsto | Critério de aceite |
| --- | --- | --- |
| Certificação do dataset | `learning/dataset_provenance.py` | Fonte Binance, SHA-256 canônico, UTC, OHLCV, cobertura e gaps conferem |
| Treino neural B6 | `learning/neural_training.py` | Purge/embargo, métricas train/val/test, overfitting, scaler versionado, proveniência |
| Treino Ensemble B6 | `learning/ensemble_training.py` | Proveniência, métricas train/val/test, overfitting, gate |
| Orquestração/promoção | `learning/b6_pipeline.py` | Staging isolado; três pipelines; promoção atômica somente se todos passarem |
| Harness real | `scripts/homologation/b6_real_market_training.py` | Executa BTCUSDT/ETHUSDT, grava JSON e não toca no runtime se reprovado |
| Testes | `tests/test_b6_real_data_pipeline.py` | Proveniência, tamper, vazamento, overfitting, scaler e promoção |
| Relatórios | `docs/ENGINEERING_B6_*.md` | Implementação, dados, validação, evidência e blockers |

## 4. Regras mantidas

- Dados sintéticos continuam válidos para engenharia, mas nunca para certificação de mercado.
- Nenhum artefato reprovado será promovido ou ativado.
- Nenhuma ordem Mainnet, frontend, commit, push ou deploy.
- Nenhum segredo será lido, impresso ou persistido.
- B5 (ledger, risco, Testnet, HOLD e resiliência) permanece intacta.

## 5. Decisão

`AUDIT PASSED` para iniciar a implementação, condicionada à reidratação e à
conferência dos hashes B1. Se a reidratação falhar, o estado correto é
`BLOCKED (dataset B1 indisponível)` e nenhum substituto sintético será usado.

## 6. Resultado pós-implementação

A reidratação e a conferência dos 94 ZIPs/94 hashes de dados passaram. Os três
pipelines executaram em BTCUSDT/ETHUSDT, mas **0/6 modelos passaram nos gates**;
nenhum artefato foi promovido. A suíte completa passou com **725 testes**.
O estado final é `PARTIALLY_COMPLETED` (engenharia/testes PASSED; qualificação
de modelo pendente no VPS), documentado em
`ENGINEERING_B6_IMPLEMENTATION_REPORT.md`.

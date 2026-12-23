# ENGINEERING B10 — LACUNAS RESTANTES E BLOQUEIOS

Data: 2026-12-12 (UTC) · HEAD `649a763` · Sem commit, push, deploy ou Mainnet.

## 1. Leitura honesta

A B10 fecha a integração B8–B10 em engenharia, mas não transforma o projeto em
um sistema lucrativo ou autorizado para produção. As lacunas abaixo são
materiais e nenhuma foi mascarada por mock, fixture ou skip convertido em
PASSED. A distinção central é: **o pipeline funciona e falha fechado**; o
**edge econômico e a operação em VPS ainda não foram provados**.

## 2. Lacunas de modelo e edge

| ID | Lacuna | Evidência | Impacto | Pré-requisito |
| --- | --- | --- | --- | --- |
| B10-M1 | 0/6 modelos reais qualificados | B6: Transformer BTC 0,5171/0,5107; ETH 0,5012/0,4998; LSTM BTC 0,5042/0,4919; ETH 0,5098/0,4818; Ensemble BTC 0,4159/0,4002; ETH 0,4315/0,4554; retornos negativos em todos | Nenhuma autonomia financeira; runtime sintético | Nova hipótese/features com edge OOS, treino em VPS/GPU e walk-forward |
| B10-M2 | Artefatos ativos são sintéticos | `production_eligible=false`; `_model_approval_report` recusa | G4 bloqueia ordem autônoma | Promover somente artefato real aprovado pelo registry |
| B10-M3 | Sem treino longo/walk-forward multi-fold na B10 | B6 usou orçamento curto; B7 usou 2 épocas | Não há estimativa robusta de generalização | VPS com orçamento autorizado |
| B10-M4 | Sem alegação de lucratividade | B5 n=1; B6 retornos negativos; B7 modelos reprovados | Decisão econômica permanece inconclusiva | Amostra OOS representativa e custos realistas |

Não relaxar thresholds de acurácia, retorno, MSE ou overfitting para “passar”
um modelo. O registry recusa candidato sem validação/teste, acurácia abaixo do
threshold, retorno não positivo, MSE pior ou overfitting; essa é a proteção
correta e deve permanecer.

## 3. Lacunas de gates e contrato

| ID | Lacuna | Detalhe | Risco | Tratamento |
| --- | --- | --- | --- | --- |
| B10-G1 | G2 aceita preço manual positivo sem timestamp quando não há `data_quality` | `_data_quality_gate` retorna `price_contract_valid` se `observed_at` ausente | Cotação manual pode não ter prova de frescor | Exigir timestamp em produção ou preencher `quote_observed_at` sempre |
| B10-G2 | Multi-tenant não implementado | `TENANT_MODE` só aceita `single`; G8 recusa outro modo | Implantação compartilhada não é possível | Provisionamento por tenant ou projeto B8-multi |
| B10-G3 | `account_id` default é `default_account` em status/logs | Rotas `/status` e `/logs` consultam a conta default | Usuário autenticado não tem conta própria no contrato single | Documentado; multi-tenant exigiria escopo por conta |
| B10-G4 | Snapshot de decisão é opcional quando há `model_vote` | G6 aceita `model_vote` como evidência transitória | Menos rastreabilidade que snapshot completo | Endurecer quando o Core passar snapshot em todos os caminhos |
| B10-G5 | `signal_validated` é preservado até pré-envio, mas é um booleano de confiança interna | O boundary não reconstrói a decisão original | Dependência de o Core não perder o campo | Manter testes B8/B9 e revisar em mudanças do engine |

O G2 é a lacuna de gate mais relevante para produção. A recomendação é tornar
o timestamp obrigatório para ordens manuais em produção, mantendo a
compatibilidade atual apenas para o Sandbox. Isso deve ser feito com teste
explícito de cotação fresca e cotação expirada.

## 4. Lacunas de integrações externas

| ID | Lacuna | Evidência | Impacto |
| --- | --- | --- | --- |
| B10-E1 | AWS KMS real não reexercitado na B10 | 2 skips em `test_aws_kms_integration.py` + 2 em B4 | Cofre real não revalidado nesta execução |
| B10-E2 | Binance Testnet real não reexercitado na B10 | 4 skips (3 B4 + 1 user-data-stream) | Ordem/fill real não revalidados nesta execução |
| B10-E3 | Demo Trading segue bloqueado por região | HTTP 451 histórico | Não é alvo; Testnet é o alvo de homologação |
| B10-E4 | Sem browser E2E | Nenhum Playwright/Selenium na B10 | UI validada por testes de assets/API, não por navegador real |

A B4 já validou KMS e Testnet em 2026-12-06/08, mas a B10 não teve as
credenciais no ambiente. A evidência histórica é preservada; a revalidação
atual permanece pendente.

## 5. Lacunas operacionais de VPS

| ID | Lacuna | Estado | Pré-requisito |
| --- | --- | --- | --- |
| B10-O1 | VPS não provisionada | Ausente | Host, DNS, SSH, firewall, TLS |
| B10-O2 | Preflight rodou localmente | 12/12 no Sandbox | Repetir no host real |
| B10-O3 | Sem medição de latência/throughput | Não executado | Benchmark autorizado |
| B10-O4 | Sem soak de 24–72 h | Não executado | Janela autorizada |
| B10-O5 | Backup/restore não executado na VPS | Script presente; teste `pg_dump`/`pg_restore` existe localmente | Ensaio em projeto/volume separado |
| B10-O6 | Prometheus/alertas não exercitados com scrape real | Arquivos presentes | Subir stack e validar firing |
| B10-O7 | TLS/Nginx não validados em host real | Configuração presente | Certificado e `REQUIRE_TLS_PROXY=true` |
| B10-O8 | Sem hardening de SO/container na VPS | Compose tem `read_only`, `no-new-privileges`, `cap_drop` | Revisão de host, firewall e atualizações |

O preflight local passou, mas não substitui o preflight no VPS. O compose é
válido sintaticamente, mas nenhum container da stack VPS foi iniciado nesta
fase.

## 6. Lacunas de evidência e processo

| ID | Lacuna | Impacto |
| --- | --- | --- |
| B10-P1 | Nenhum commit/push/deploy autorizado | Trabalho permanece no working tree; HEAD `649a763` |
| B10-P2 | Sem Mainnet/ordem real | Live continua bloqueado por política |
| B10-P3 | Matriz de 216 é seleção, não regressão completa | A regressão completa de 761 é a referência |
| B10-P4 | Sem SAST/dependency scan externo | Apenas `pip check` e auditoria estática própria |
| B10-P5 | Sem teste de caos de rede | Resiliência testada por falhas simuladas |

## 7. O que não é lacuna

A ausência de commit, push, deploy e Mainnet **não é falha**; é uma restrição
explícita do usuário e foi respeitada. A ausência de KMS/Testnet nesta execução
é condicional, não uma regressão: os testes foram skipped por falta de
credenciais, não reprovados. A ausência de modelo qualificado é um resultado
científico válido: os gates reprovaram candidatos sem edge, como deveriam.

## 8. Ordem recomendada de fechamento

Primeiro, provisionar a VPS e repetir o preflight estrito, TLS e
backup/restore. Segundo, executar benchmark, soak e browser E2E em shadow.
Terceiro, treinar/walk-forward os modelos com orçamento real e promover apenas
o que passar pelo registry. Quarto, endurecer G2 e o snapshot de decisão.
Quinto, só então avaliar autorização live, com aprovação explícita e sem
relaxar nenhum gate.

## 9. Veredito

**Engenharia: PASSED.** **Produção: BLOCKED** por modelo real ausente,
validação operacional de VPS incompleta e autorização live inexistente. As
lacunas estão registradas com pré-requisito exato; nenhuma foi escondida.

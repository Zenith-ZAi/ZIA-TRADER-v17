# Revisão de backlog e prioridade — B1, B4, B6, B8-multi

Data: 2026-11-30 · Insumo: `ENGINEERING_BLOCKERS.md`, `ENGINEERING_PHASE_TRACKER.md`,
decisões B3/B8 e estado após o merge do PR #39.

## Situação de cada frente

| ID | O que bloqueia | Dependência real | Custo de destravar | Quem destrava | Risco de destravar |
| --- | --- | --- | --- | --- | --- |
| **B1** | Fases 3 e 5 (features, ensemble, LSTM/Transformer) e validação OOS da Fase 4 | Fonte de dados aprovada: instrumento, timeframe, timezone, política de gaps, período e proveniência | Médio (ingestão + validação + proveniência) | **Proprietário** decide a fonte | Baixo: dado ruim gera modelo ruim, não perda financeira direta |
| **B4** | Lease/lock distribuído e execução multi-worker | Serviço Redis (ou fakes formalizados) | **Baixo**: Redis roda no próprio Sandbox/VPS, sem dependência externa | **Engenharia**, sem credencial | Baixo: falha de lock é detectável por teste de concorrência |
| **B6** | Artefato neural aprovado (Fase 5) | GPU/VPS dedicada **e** dataset de B1 | Alto (hardware + treino + validação OOS) | Proprietário (hardware) após B1 | Médio: modelo não validado pode gerar sinal enganoso |
| **B8-multi** | Isolamento por tenant | Provisionamento de tenant, backfill de dados legados, contrato de risco/ledger por tenant, revisão humana | Alto (arquitetura) | Proprietário (decisão de produto) | **Alto**: risco financeiro e de vazamento entre contas |

## Leitura de prioridade

**B1 é o gargalo de valor.** Três frentes (features de produção, regime OOS e
modelos) estão paradas pelo mesmo motivo: não existe dataset autorizado com
proveniência. Nenhuma quantidade de engenharia de código resolve isso — é uma
decisão sua sobre fonte, instrumento e período. Enquanto B1 não fecha, B6 não
faz sentido: treinar rede neural sem dado aprovado produz artefato que não pode
ser promovido.

**B4 é o melhor retorno por esforço agora.** Não depende de credencial nem de
decisão de produto: Redis pode ser instalado no Sandbox e no VPS, e o que falta é
validar lease/lock contra um serviço real em vez de fakes. Isso fecha uma lacuna
de confiabilidade de implantação (execução concorrente, rearm, idempotência de
ordem) que hoje só é testada em processo único. É trabalho que posso executar de
ponta a ponta nesta sequência.

**B6 deve esperar B1 e hardware.** Sem dado aprovado, treino pesado só consome
recurso. Sem GPU/VPS, o treino não termina em tempo útil. Ordem correta: B1 →
hardware → B6.

**B8-multi deve continuar fechado.** A decisão de 2026-11-29 foi single-tenant
explícito, com recusa em Settings e no startup. Reabrir exige provisionamento,
backfill, contrato de risco por tenant e revisão humana — é um projeto, não uma
unidade. Reabrir sem esses itens reintroduz exatamente o risco que a decisão
eliminou (principal autenticado operando a mesma conta financeira).

## Prioridade recomendada

1. **B4 (agora, engenharia)** — instalar Redis no Sandbox, substituir fakes por
   serviço real nos testes de lease/lock, provar concorrência multi-processo e
   documentar o requisito de implantação. Sem dependência externa.
2. **B1 (decisão sua, em paralelo)** — definir fonte, instrumento, timeframe,
   timezone, política de gaps e período. Com isso, Fases 3/4/5 destravam.
3. **B6 (depois de B1 + hardware)** — treino OOS real com artefato `v2`.
4. **B8-multi (somente por decisão de produto)** — tratar como projeto próprio,
   com os quatro pré-requisitos acima.

Paralelamente, duas frentes de homologação continuam pendentes de você:
credencial AWS para fechar B3 (`docs/ENGINEERING_B3_KMS_AUDIT.md`) e correção da
chave da Testnet para fechar B2 (`docs/ENGINEERING_B2_HOMOLOGATION_RUN.md`).

## O que não muda

Nenhuma dessas frentes autoriza abrir live trading, autonomia, ensemble runtime,
ordens reais ou multi-tenant. Os gates permanecem fechados independentemente da
prioridade escolhida.

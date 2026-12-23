# B17 — plano de validação integrada

Data: 2026-12-22. Status: **planejada, não iniciada**. Base obrigatória: B16 consolidada e integração histórica B15 validada. Fonte complementar: `UpgradeB15-17.txt` anexado nesta sessão. As etapas a seguir não autorizam ordens reais, Mainnet, autonomia ou deploy.

## Sequência recomendada

O anexo descreve uma trilha ampla de inteligência e decisão. A B16 existente já entregou histórico real, proveniência e alimentação do frontend. Para não reabrir trabalho consolidado nem deixar um segundo escopo com o mesmo nome, a trilha restante fica organizada assim:

1. **B17.1 — Auditoria B15 conectada ao core.** Inventariar o que está implementado e ligado, implementado mas desconectado, mock-only, sem validação ou sem features utilizadas. Reconhecer padrões de vela e gráficos avançados existentes, suporte/resistência, tendência, volume, volatilidade, indicadores, regime, notícias/sentimento e features. Não duplicar `MarketRegimeDetector`, `PatternMemory`, NewsProcessor, feature builders ou VotingSystem.
2. **B17.2 — Decisão inteligente e rastreável.** Integrar features B15 a Transformer/LSTM/Ensemble, Strategy Engine, VotingSystem, risco, OrderManager, broker virtual e ledger. Preservar votação aprovada e Gates. Testar os 15 cenários do anexo em fixtures controlados: tendências, lateralização, volatilidade, choque, volume, falso rompimento, reversão, sinais conflitantes, sentimento, dados ausentes/antigos, desacordo e falha de conectividade. BUY, SELL, HOLD e BLOCKED devem trazer rastreabilidade, justificativa, outputs, risco, Gates e proveniência. Padrão de vela não autoriza ordem; confiança não calibrada não é probabilidade.
3. **B17.3 — Validação de estratégias.** Replay cronológico com dados reais históricos e separação treino/validação/teste, purge/embargo quando houver modelos, execução em `closed_at`, sem acesso à vela futura. Cobrir entrada/saída, stop/alvo, sizing, exposição, drawdown, taxas, spread, slippage, liquidez e sinais conflitantes. Nenhum peso é atualizado automaticamente a partir do teste.
4. **B17.4 — Pipeline virtual integrado.** Market Data → B15 → B16 AI Models → Strategy → Risk/Gates → OrderManager → Virtual Broker ou Testnet autorizada → Ledger → Performance. Cobrir idempotência, duplicidade, lifecycle, rejeição, fill parcial, taxas, PnL, reconciliação, recovery e fail-closed.
5. **B17.5 — Evidência de performance separada.** Registrar contagem BUY/SELL/HOLD, falsos sinais, win rate, expectativa líquida, profit factor, drawdown, retorno líquido, desempenho por regime, concordância de modelos, rejeição por risco, falhas de qualidade e latência. Separar sintético, replay histórico, mercado ao vivo com execução simulada e Testnet. Nunca apresentar retorno de backtest como lucro futuro.

## Critérios de entrada e saída

A entrada exige B16 com regressão sem falhas, histórico real e frontend conectado. Antes de mudanças, conferir o working tree, relatórios B15/B16, testes e ligações reais. Reutilizar módulos aprovados; não redesenhar cofre, identidade, broker, ledger ou Gates sem defeito comprovado.

A saída da B17 exige relatório `ENGINEERING_B17_INTEGRATION_VALIDATION_REPORT.md` com arquivos alterados, módulos reutilizados, evidências, passed/failed/skipped/deselected, dependências externas, blockers, segurança, limitações e restrições de produção. Um teste de integração não executado mantém a B17 incompleta. Nenhuma conclusão financeira é feita somente a partir de backtest.

## Limites do Sandbox e preparação VPS

O Sandbox pode validar padrões, estratégias, reação a volatilidade, BUY/SELL/HOLD/BLOCKED, risco, replay, broker virtual e ledger com testes focados e leves. Treinamento pesado, estabilidade prolongada, soak, throughput, latência operacional, backup/restore e validação contínua ficam para VPS autorizada. Não gerar credenciais automaticamente, não acessar APIs externas sem autorização e não usar proxy/bypass para contornar bloqueios de região.

A recomendação após a validação integrada é preparar VPS shadow/paper somente leitura e execução simulada, com PostgreSQL/Redis persistentes, TLS, cofre, métricas e backup. A Testnet externa continua dependente de uma janela/região estável e do escopo autorizado. Live e Mainnet permanecem desligados até aprovação humana e todos os pré-requisitos.

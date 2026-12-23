# ENGINEERING B11 — SECURITY REVIEW

Data: 2026-12-14 (UTC) · Sandbox Manus · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem financeira real.

## 1. Escopo

A revisão cobre o caminho exercitado na B11: `OrderManager`, gates G1–G12,
`RiskAI`, `ExecutionEngine`, `OCOManager`, adapter Binance Spot Testnet,
`PositionManager`/ledger, `OrderReconciler`, Redis, PostgreSQL e os harnesses
B11. O objetivo é verificar isolamento de credenciais, ownership autenticado,
permissões da exchange, limites de risco, circuit breakers, integridade do
ledger, fail-closed e ausência de segredos em logs/evidência.

## 2. Veredito

**PASSED em engenharia, com riscos residuais documentados.** Nenhum segredo
real foi encontrado no repositório, nos logs ou nas evidências. Nenhuma ordem
foi enviada à Mainnet. O live trading permaneceu desligado. O kill switch
global/por conta continua sendo aplicado antes da execução, e falhas de leitura
do controle de emergência bloqueiam a ordem.

## 3. Credenciais e isolamento

| Verificação | Resultado |
| --- | --- |
| Credenciais AWS/Testnet fora do repositório | `~/.aws/credentials`, `~/.aws/config`, `~/.zia/b4.env` |
| Permissões dos arquivos | `600` nos três arquivos |
| Valores exatos de `AWS_ACCESS_KEY_ID` no repositório | 0 ocorrências |
| Valores exatos de `AWS_SECRET_ACCESS_KEY` no repositório | 0 ocorrências |
| Valores exatos de `BINANCE_TESTNET_KEY` no repositório | 0 ocorrências |
| Valores exatos de `BINANCE_TESTNET_SECRET` no repositório | 0 ocorrências |
| Padrão `AKIA[0-9A-Z]{16}` | 0 ocorrências |
| Bloco `BEGIN ... PRIVATE KEY` | 0 ocorrências |
| Atribuição real de segredo Binance em código | 0; o script de importação apenas referencia nomes de campos |
| Evidência Testnet com chave/segredo | Não; o harness redige chaves e segredos |
| Evidência de IA com credencial | Não |

O identificador da CMK (`ZIA_AWS_KMS_KEY_ID`) e a região aparecem em
documentação histórica B3/B4. Não são chave secreta nem senha, mas são
identificadores operacionais sensíveis. Recomenda-se mascará-los em documentação
futura e manter a key policy restrita ao usuário IAM de serviço.

## 4. Ownership e autenticação

- O caminho manual exige `get_trader_user`; `source` diferente de `manual` é
  recusado pela API.
- O `OrderManager` recebe o `user_id` autenticado e valida a propriedade do
  token de confirmação; um token de outro usuário não confirma a ordem.
- O backend continua **single-tenant explícito** (`TENANT_MODE=single`).
  `multi`/`shared` é recusado por Settings e startup. Isolamento multi-tenant
  não existe e não foi declarado como aprovado.
- Credenciais de exchange não são aceitas no payload da ordem; o adapter usa o
  cofre/ambiente configurado fora do repositório.

## 5. Permissões da exchange e superfície live

- O harness valida que `BINANCE_MODE=testnet` e que a URL contém
  `testnet.binance.vision`; qualquer outro host é recusado.
- `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`, `LIVE_KILL_SWITCH=true`,
  `SHADOW_MODE_ENABLED=true` no processo auditado.
- O adapter não acessa `api.binance.com` nem hosts Mainnet.
- A chave Testnet usada é de Spot Testnet; nenhuma permissão de saque foi
  exercitada.
- O `ExecutionEngine` consulta o kill switch antes de enviar e falha fechado se
  o controle estiver indisponível.

## 6. Gates e fail-closed

| Gate | Verificação B11 |
| --- | --- |
| G1 | Startup/conexão; adapter desconectado bloqueia |
| G2 | Preço positivo, timestamp e frescor; produção/staging recusam timestamp ausente |
| G3 | Sinal/saída válidos |
| G4 | Voto de modelo presente e aprovado; sintético não aprovado é recusado |
| G5 | Voto pronto, coerente e acima do threshold |
| G6 | Autorização da decisão |
| G7 | Risco de entrada/saída |
| G8 | Conta/saldo verificáveis |
| G9 | Modo, fonte e flags de execução |
| G10 | Posição persistida consistente; venda sem posição é bloqueada |
| G11 | Kill switch livre |
| G12 | Reconciliação saudável/completa |

A B11 corrigiu G2 para não aceitar cotação sem prova de observação em
produção/staging. O Sandbox mantém compatibilidade explícita, documentada como
exceção de desenvolvimento. A reconciliação continua `attention` para intents
normais sem ordem remota; proteções ativas são reconhecidas separadamente para
não gerar falso bloqueio.

## 7. Limites de risco e circuit breaker

- `MAX_RISK_PER_TRADE` foi mantido em 0,0002 no harness Testnet.
- O `RiskAI` ajustou a quantidade inicial para ~0,01625–0,01639 BTC, respeitando
  o risco configurado e o mínimo da exchange.
- `CIRCUIT_BREAKER_ENABLED=false` no Sandbox; o circuit breaker não foi
  declarado como testado em carga real.
- O kill switch global/por conta foi mantido ativo; a execução não o contorna.
- Nenhum limite de risco foi relaxado para obter sucesso no harness.

## 8. Ledger e reconciliação

- O ledger `position_ledger_v1`/`position_fill_v1` registrou entrada, saída,
  taxas e PnL realizados.
- A saída fechou a posição (`remaining_positions=0`) e manteve 2 fills.
- O reconciler final retornou `status=ok`, `open_orders_count=0`,
  `untracked_remote_client_order_ids=[]`,
  `local_intents_without_remote_order=[]` e `unresolved_order_intents=[]`.
- Ordens de proteção são persistidas em `protection_orders` e reconhecidas como
  rastreadas; após a saída, são canceladas para não abrir posição oposta órfã.
- O adapter registra o símbolo de ordens descobertas por `openOrders`, o que
  permite cancelamento após restart/limpeza.

## 9. Testes de segurança executados

| Suíte | Resultado |
| --- | --- |
| Regressão completa com PostgreSQL/Redis/credenciais | 776 passed, 0 failed, 0 skipped |
| B11 dedicados | 7 passed |
| Integrações reais B4/KMS/Testnet/Redis | 31 passed |
| Harness Testnet | PASSED, `mainnet_used=false` |
| Cenários de IA | 11 fail-closed, 0 autorizados |

## 10. Riscos residuais

| ID | Risco | Severidade | Mitigação/estado |
| --- | --- | --- | --- |
| B11-S1 | 0/6 modelos reais `production_eligible` | Alta para produção | G4 bloqueia autonomia; nenhum modelo promovido |
| B11-S2 | Identificador da CMK visível em docs históricas | Baixa | Não é segredo; mascarar em docs futuras |
| B11-S3 | `AUTH_MODE=demo` é default de desenvolvimento | Baixa | Produção reprova demo; VPS exige `env`/`database` |
| B11-S4 | Sem soak/latência/throughput em VPS | Média | Fora do Sandbox; blocker de produção |
| B11-S5 | Sem browser E2E | Baixa | `/ui` validado por API/assets, não por navegador real |
| B11-S6 | Multi-tenant inexistente | Média | Single-tenant explícito; `multi` recusado |
| B11-S7 | Testnet não prova comportamento Mainnet | Média | Mainnet proibida sem autorização explícita |

## 11. Conclusão

Não foi encontrado vazamento de chave/segredo real, bypass de gate, execução
live, path traversal ou ordem Mainnet. As falhas de integração encontradas na
Testnet foram corrigidas e cobertas por testes. A aprovação de segurança é
válida para o escopo Sandbox/Testnet; produção continua bloqueada pelos riscos
residuais e pela ausência de modelo real/VPS.

# B2 — Credenciais de exchange e homologação

Data: 2026-11-30 · Status: **integração de credenciais implementada; homologação
externa pendente de assinatura do proprietário**

## O que mudou nesta rodada

Antes, o adapter da Binance e o adapter CCXT liam `BINANCE_API_KEY` /
`BINANCE_SECRET_KEY` diretamente de `Settings` (variável de ambiente). Com o
cofre B3 funcional, a credencial passa a ser resolvida por um único ponto,
`security/exchange_credentials.py`, com estas regras:

1. **Cofre configurado** (`CREDENTIAL_VAULT_BACKEND != none`) → a credencial só
   pode vir do cofre, nas referências `binance/api_key` e `binance/api_secret`.
   Erro de cofre **nunca** cai para ambiente.
2. **Cofre não configurado, ambiente de desenvolvimento** → fallback para
   `Settings`, rotulado como `source="environment"` para que a origem seja
   auditável.
3. **Produção/staging sem cofre** → resolução recusada. Credencial de exchange
   não pode viver em variável de ambiente no ambiente que move dinheiro.
4. `required=False` preserva o caminho público (leitura de mercado sem
   credencial), mas não relaxa as regras 1 e 3.

Consumidores atualizados: `execution/binance_adapter.py` (e, por herança,
`execution/mainnet_adapter.py`) e `execution/market_connector.py` (`CCXTAdapter`).
Erros são traduzidos para o tipo do consumidor (`BinanceAdapterError`,
`MarketConnectorError`), sem mensagem com valor de segredo.

## Invariantes provadas por teste (14 casos)

- ambiente em desenvolvimento resolve e é rotulado;
- produção recusa ambiente, com e sem `EXCHANGE_CREDENTIAL_SOURCE=environment`;
- cofre tem precedência sobre ambiente;
- falha de cofre não faz fallback, mesmo com credencial presente no ambiente;
- segredo ausente ou parcial no cofre falha fechado;
- credencial incompleta no ambiente é recusada;
- `required=False` devolve `None` sem credencial e continua recusando em produção;
- `repr`/`str`/`describe` não expõem valores;
- adapter aceita credencial injetada e traduz falha de cofre;
- `CCXTAdapter` devolve `(None, None)` para acesso público e traduz falha.

## Critérios de homologação (pendentes de assinatura)

Nenhum item abaixo foi executado; todos exigem decisão e credencial do
proprietário. Sem eles, B2 permanece aberto e o gate de execução real continua
fechado.

| # | Critério | Evidência exigida | Estado |
| --- | --- | --- | --- |
| 1 | Conta de testnet/demo da exchange | captura de tela do painel com UID e permissões (somente leitura + spot, sem saque) | pendente |
| 2 | Chaves de API provisionadas no cofre | `EnvelopeVault.status()` com `entries >= 2` e `source="vault"` no adapter | pendente |
| 3 | Janela de homologação | data/hora, instrumento, timeframe e duração acordados | pendente |
| 4 | Limites de risco | notional máximo por ordem, número máximo de ordens, kill switch testado | pendente |
| 5 | Reconciliação | ordens e saldos do adapter conferem com o extrato da exchange | pendente |
| 6 | Observabilidade | logs sem segredo, métricas de latência e taxa de rejeição | pendente |
| 7 | Rollback | procedimento para revogar chave e voltar a `BINANCE_MODE=simulated` | pendente |
| 8 | Assinatura | registro datado do proprietário autorizando a janela | pendente |

## O que continua proibido

Live trading, ordens reais, autonomia e ensemble runtime seguem bloqueados. A
implementação desta unidade **não** habilita execução real: ela apenas garante
que, quando a credencial existir, ela venha do cofre e que a ausência de cofre
em produção falhe fechada.

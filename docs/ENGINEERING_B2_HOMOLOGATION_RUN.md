# B2 — Execução de homologação na Binance Spot Testnet (tentativa 1)

Data: 2026-11-30T03:01Z · Ambiente: Sandbox Manus (aarch64) · Script:
`teste_testnet.py` · Endpoint: `https://testnet.binance.vision`

## Resultado

| Passo | Resultado | Evidência |
| --- | --- | --- |
| 0. Guarda de endpoint | **ok** | host validado como `testnet.binance.vision`; HTTPS; nenhuma outra URL aceita |
| 1. `client.time()` | **ok** | `serverTime=1796007662022` (endpoint público respondeu) |
| 2. Saldos | **não executado** | `account()` exige assinatura e foi recusado |
| 3. Compra a mercado 0,001 BTC | **não enviada** | bloqueado no passo 2 |
| 4. Venda a mercado 0,001 BTC | **não enviada** | bloqueado no passo 2 |
| 5. Saldo final | **não executado** | bloqueado no passo 2 |

Resposta da API na chamada autenticada:

```
HTTP 401 · code -2015 · "Invalid API-key, IP, or permissions for action."
```

## Diagnóstico executado

| Verificação | Resultado | Interpretação |
| --- | --- | --- |
| Assinatura HMAC gerada localmente (cliente próprio, não só o conector) | mesma recusa 401/-2015 | não é bug do `binance-connector` |
| Offsets de relógio (servidor − local) | **−277 ms** | dentro da tolerância; não é erro de `timestamp` (que seria `-1021`) |
| IP de saída do Sandbox | `37.142.149.243` | candidato a bloqueio por allowlist de IP na chave |
| `demo-api.binance.com` e `api.binance.com` | **HTTP 451** (região restrita) | inacessíveis deste Sandbox; apenas a Testnet responde |
| Formato da chave | 64 caracteres, sem espaços/quotes residuais | extração do `.env` está correta |

`-2015` cobre três causas e a API não as distingue. Em ordem de probabilidade
para este caso:

1. **Allowlist de IP na chave**: a chave foi criada com restrição de IP e o IP do
   Sandbox não está nela. É a causa mais comum quando a chave funciona em outra
   máquina e falha aqui.
2. **Permissões da chave**: falta "Enable Reading" (e "Enable Spot & Margin
   Trading" para ordens) na chave.
3. **Chave de outro ambiente**: a chave é de *Demo Trading* (outro host) e não da
   *Spot Testnet*, ou foi regenerada/revogada depois da cópia.

Nada disso é corrigível do lado do Sandbox: exige ação no painel da Testnet.

## O que fazer para a tentativa 2

1. Em `testnet.binance.vision`, abrir a chave e conferir:
   - "Restrict access to trusted IPs only" **desmarcado**, ou incluir
     `37.142.149.243`;
   - permissões "Enable Reading" e "Enable Spot & Margin Trading" marcadas;
   - a chave pertence ao ambiente **Spot Testnet** (não ao Demo Trading).
2. Se necessário, gerar um par novo e atualizar o `.env` do Sandbox.
3. Reexecutar `python teste_testnet.py` — a sequência completa (time, saldos,
   compra, espera de 3s, venda, saldo final) roda sem alteração de código.

## Postura e limites desta execução

Nenhuma ordem foi enviada, nenhum saldo foi consultado e nenhuma conclusão de
homologação é registrada. O item B2 continua **aberto**; o que existe agora é
evidência de que a guarda de endpoint e o caminho público funcionam, e de que a
autenticação está bloqueada por configuração da chave.

Segurança: as credenciais ficaram apenas em `.env` (modo `600`, coberto por
`.gitignore`, confirmado com `git check-ignore`); nenhum valor foi impresso em
log, terminal, commit ou neste relatório. O IP de saída registrado é
infraestrutura do Sandbox, não segredo.

---

# Tentativa 2 — credenciais de Demo Trading (`demo-api.binance.com`)

Data: 2026-11-30T03:28Z · Credenciais rotacionadas (par novo, 64/64 caracteres) ·
Endpoint no `.env`: `https://demo-api.binance.com`

## Resultado: bloqueio regional (HTTP 451), antes de qualquer autenticação

| Verificação | Resultado | Interpretação |
| --- | --- | --- |
| `GET /api/v3/time` no demo (público) | **451** | bloqueio por IP/região, não por chave |
| `GET /api/v3/account` no demo (assinado) | **451** | a chave sequer é avaliada |
| Mesma URL com User-Agent de navegador | **451** | não é filtro de cliente |
| IPv6 | indisponível no Sandbox | não há rota alternativa |
| IP de saída | `37.142.149.243` | região restrita para o ambiente demo |
| `GET /api/v3/time` na Testnet | **200** | Testnet continua alcançável |
| Mesmas chaves novas na Testnet (assinado) | **401 / -2015** | são chaves do ambiente demo, não da Testnet |

Mensagem da exchange: `Service unavailable from a restricted location according
to 'b. Eligibility' in https://www.binance.com/en/terms`.

## Conclusão

O bloqueio é de **rede/região**, não de credencial: o endpoint de Demo Trading
recusa qualquer requisição originada do IP do Sandbox, inclusive públicas. Não
há, neste ambiente, proxy, IPv6 ou segundo ambiente autorizado que ofereça outra
saída — verificado com `manus-device` (apenas o Sandbox está disponível).

Nenhuma ordem foi enviada, nenhum saldo foi lido. B2 permanece aberto.

## Dois caminhos para destravar

**A. Chaves da Spot Testnet (mais rápido, funciona daqui).** Em
`testnet.binance.vision`, criar/ajustar chave com "Enable Reading" e "Enable Spot
& Margin Trading", allowlist de IP desativada ou contendo `37.142.149.243`, e
apontar `BINANCE_TESTNET_URL=https://testnet.binance.vision`. O script roda sem
mudança.

**B. Executar em host de região permitida.** Copiar `teste_testnet.py` e `.env`
para uma VPS/instância em região aceita pela Binance e rodar
`bash scripts/homologation/run_smoke.sh` (cria venv isolado, instala
`binance-connector` e `python-dotenv`, executa o mesmo fluxo). É o caminho que
casa com a recomendação de baixa latência perto da exchange, mas exige
infraestrutura sua.

---

# B2 — Homologação na Binance Spot Testnet (tentativa 3) — APROVADO

Data: 2026-11-30T04:43Z · Ambiente: Sandbox Manus (aarch64) · Scripts:
`teste_testnet.py` e `scripts/homologation/b2_credentials_probe.py` · Endpoint:
`https://testnet.binance.vision` · Credencial: Spot Testnet (chaves de 64
caracteres, allowlist de IP desativada), importada por
`.engineering/import_testnet_env.py` sem eco em log.

## Execução do fluxo de ordens

| Passo | Resultado | Evidência |
| --- | --- | --- |
| 0. Guarda de endpoint | **ok** | host `testnet.binance.vision`, HTTPS, produção recusada |
| 1. `client.time()` | **ok** | `serverTime=1796013776047` |
| 2. Saldos iniciais | **ok** | BNB=1, BTC=1, ETH=1, USDT=10000 |
| 3. Compra a mercado 0,001 BTC | **FILLED** | `orderId=19193747`, `executedQty=0.00100000`, `quoteQty=60.27401000` |
| 4. Venda a mercado 0,001 BTC | **FILLED** | `orderId=19193751`, `executedQty=0.00100000`, `quoteQty=60.27400000` |
| 5. Saldo final | **ok** | USDT `9999.99999000` |
| 6. Posição zerada | **ok** | BTC=1 (estoque de testnet intacto) |
| 7. Veredito do script | **APROVADO** | compra e venda `FILLED`, round-trip completo |

Custo do round-trip: `-0.00001 USDT` (spread/slippage de testnet). Nenhuma
credencial foi impressa; o script só emite IDs, status e quantidades.

## Prova do caminho de credencial do código (B2)

`b2_credentials_probe.py` exercita `security/exchange_credentials.py` e o cliente
CCXT em modo sandbox, **sem enviar ordens**:

| Verificação | Resultado |
| --- | --- |
| Credencial resolvida pelo código | **PASS** |
| Origem declarada `environment` | **PASS** |
| Par de chaves completo (64/64) | **PASS** |
| `repr`/`describe` sem valores de segredo | **PASS** |
| Produção recusa credencial via ambiente | **PASS** |
| Cofre configurado (`aws-kms`) não cai para ambiente | **PASS** |
| Override `environment` barrado em produção | **PASS** |
| Endpoint restrito à Spot Testnet | **PASS** |
| Ticker público `BTC/USDT` | **PASS** (`last=60286.66`) |
| Saldo privado autenticado | **PASS** (517 ativos com saldo > 0) |

Veredito: `RESULTADO: APROVADO — credencial B2 aceita pela Spot Testnet (sem ordens)`.

## Estado do B2

- Caminho de credencial (código) **validado** contra a exchange real de testnet.
- Fluxo de ordens (compra/venda a mercado, round-trip) **validado** com ordens
  `FILLED` e IDs registrados acima.
- Ambiente Demo Trading (`demo-api.binance.com`) permanece **HTTP 451** por
  região — não é bloqueio de chave; a homologação foi concluída na Spot Testnet,
  que é o alvo canônico de teste.
- Pendente para fechar B2 em produção: credencial no cofre AWS KMS (B3) em vez
  de `.env`, e `EXCHANGE_CREDENTIAL_SOURCE` sem override de ambiente.

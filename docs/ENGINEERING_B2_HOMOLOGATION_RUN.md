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

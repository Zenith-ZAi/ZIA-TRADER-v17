# Laudo de segurança — conexão com a Exchange (credenciais, APIs, negociação)

- **Data:** 2026-12-01
- **Escopo:** cadeia de credencial Binance (Spot Testnet), transporte, autorização de endpoints, caminho de ordem, segregação de ambiente e exposição de segredos.
- **Método:** inspeção de código no `master`, verificação de permissões de arquivo, varredura de todo o histórico Git, consulta assinada à Testnet e leitura dos gates de produção.
- **Nenhum valor de chave é reproduzido neste documento.** As evidências usam prefixos/contagens, nunca o segredo.

## Veredito

**Sim, a conexão é segura para o que ela é hoje — homologação em Testnet — e não é segura para produção ainda.** As três camadas que importam estão corretas: (1) o segredo nunca entrou no repositório, (2) o transporte é TLS com host fixado e sem `verify=False`, e (3) o caminho de produção está fechado por gate explícito. O que falta não é "consertar a conexão", é **fechar lacunas de operação**: chave em disco sem cofre, ausência de rotação, IP de saída dinâmico e limites de risco por ordem.

O risco material hoje é **zero em dinheiro real**: as chaves são de Spot Testnet, que não movimenta fundos reais e não permite saque de ativos reais. O risco relevante é de **higiene operacional** e de **vazamento de padrão**, não de perda financeira.

## Evidências coletadas

| # | Controle | Resultado | Evidência |
|---|---|---|---|
| 1 | Segredo no histórico Git | **Aprovado** | 0 ocorrências dos prefixos de 10 caracteres da API key e do secret em 13.659.016 caracteres de `git log --all -p`; 0 ocorrências dos valores completos |
| 2 | `.env` versionado | **Aprovado com ressalva** | `.env` foi rastreado apenas em `a074b02` e continha **somente placeholders** (validado por padrão de tamanho/conteúdo); removido do tracking em `a020497`; hoje `git check-ignore` confirma `.gitignore:2` |
| 3 | Permissão do arquivo de segredo | **Aprovado** | `600` em `.env`; `~/.aws/credentials` e `~/.zia/aws-kms.env` também `600` e fora do repo |
| 4 | Visibilidade do repositório | **Risco** | `Zenith-ZAi/ZIA-TRADER-v17` é **público**. Qualquer commit acidental de segredo é exposição imediata e permanente no histórico |
| 5 | Transporte | **Aprovado** | Nenhuma ocorrência de `verify=False`, `ssl._create_unverified` ou equivalente no código de produção; HTTPS exigido pelo adapter |
| 6 | Fixação de host (anti-SSRF / anti-produção acidental) | **Aprovado** | `execution/binance_adapter.py` restringe `ALLOWED_HOSTS = {testnet.binance.vision, demo-api.binance.com}` e valida que o host esperado corresponde ao `BINANCE_MODE` |
| 7 | Separação do caminho de produção | **Aprovado** | `execution/mainnet_adapter.py` exige `BINANCE_MODE=live` **e** host `api.binance.com`, senão levanta `MainnetDisabledError`; kill switch default `True` (fail-closed) |
| 8 | Resolução de credencial | **Aprovado** | `security/exchange_credentials.py`: cofre tem prioridade absoluta; com cofre configurado, erro de cofre **nunca** cai para env; env é proibido em `production`/`staging` |
| 9 | Vazamento por log/`repr` | **Aprovado** | `ExchangeCredentials` usa `field(repr=False)` e `__repr__` com `api_key_present`/`secret_present`; o adapter tem uma única linha de log (`modo` + `base_url`) |
| 10 | Assinatura de requisição | **Aprovado** | HMAC-SHA256 sobre a query canônica + `recvWindow` explícito; API key só no header `X-MBX-APIKEY`, nunca na query |
| 11 | Idempotência de ordem | **Parcial** | `newClientOrderId` é suportado e há `get_order_by_client_order_id`, mas o smoke de homologação não envia `client_order_id` |
| 12 | Auditoria de permissões da chave | **Bloqueado pela Testnet** | `GET /sapi/v1/account/apiRestrictions` retorna **HTTP 404** na Testnet; não é possível verificar `ipRestrict`/`enableWithdrawals` por API. Precisa ser conferido no painel |
| 13 | IP de saída | **Risco** | IP de egress do Sandbox é **dinâmico** (observado `37.142.149.243` e depois `212.47.149.233`). Allowlist de IP por chave não é viável neste ambiente |

## O que isso significa, em linguagem de risco

**Credenciais.** O segredo vive em um arquivo `600` num disco efêmero de Sandbox, carregado por `python-dotenv`. Isso é aceitável para Testnet e **inaceitável para produção** — e o código já sabe disso: a política `fail-closed` em `exchange_credentials.py` proíbe env em `production`/`staging` e obriga o cofre. Ou seja, a arquitetura está correta; o que falta é o cofre estar operante (é exatamente o item B3, ainda travado por `AccessDenied` na AWS).

**APIs.** O adapter não é um cliente genérico: ele fixa host, exige HTTPS, separa testnet de mainnet por construção e falha fechado. Isso elimina a classe de erro mais cara em trading automatizado, que é "apontar para produção sem querer". A assinatura segue o desenho da Binance (HMAC sobre query), o que coloca a assinatura na URL — isso é do protocolo, não um defeito nosso, mas implica que **logs de proxy/access log com query string não podem existir** nesses endpoints.

**Negociação.** O smoke envia `MARKET` de 0,001 BTC e fecha 3 s depois. O risco real dessa sequência não é o preço: é **posição órfã** se o fechamento falhar (timeout, 5xx, queda de rede) — a compra já executou e a venda não. Em Testnet isso é irrelevante; em produção precisa de retry idempotente com `client_order_id`, reconciliação de posição no startup e um cap de notional por ordem. Hoje existe limite de perda diária (`risk/risk_ai.py`, `DAILY_LOSS_LIMIT_PERCENT`) e kill switch, mas **não** existe cap de notional por ordem no caminho do adapter.

## Lacunas e recomendações priorizadas

| Prioridade | Lacuna | Ação recomendada | Esforço |
|---|---|---|---|
| P0 | Chave em disco sem cofre (B3 bloqueado por IAM) | Aplicar as duas políticas (key policy + IAM) e reexecutar `scripts/homologation/aws_kms_audit.py` até `PASSED`; então migrar a credencial de exchange para `EnvelopeVault` | S (depende de você na AWS) |
| P0 | Cap de notional por ordem ausente no adapter | Rejeitar ordem cujo `quantity * price` exceda `MAX_ORDER_NOTIONAL` (default conservador), com teste negativo | M |
| P1 | Sem rotação de chave | Procedimento documentado de rotação (nova chave → cofre → revogar antiga) e carimbo `key_created_at` no status | S |
| P1 | Smoke sem idempotência | Enviar `newClientOrderId` determinístico e reconciliar por `get_order_by_client_order_id` antes de reenviar | S |
| P1 | IP de egress dinâmico | Para produção, executar em ambiente de IP fixo (VPS/Cloud Computer) e ativar allowlist de IP na chave | M |
| P2 | Permissões da chave não auditáveis na Testnet | Checklist manual no painel: saque **desabilitado**, apenas Spot, IP restrito quando houver IP fixo | S |
| P2 | Repositório público | Manter `gitleaks`/`detect-secrets` no CI como gate de pré-commit; considerar tornar o repo privado durante a fase de credenciais reais | S |

## Resposta direta às três perguntas

1. **Credenciais: seguras?** Sim para Testnet: nunca versionadas (0 ocorrências em 13,6 MB de histórico), arquivo `600`, `repr` e logs sem segredo, e política que proíbe env em produção. Não para produção até o cofre KMS estar operante e a rotação existir.
2. **APIs: seguras?** Sim. Host fixado, HTTPS obrigatório, sem `verify=False`, mainnet atrás de gate duplo (`BINANCE_MODE=live` + host exato) e kill switch fail-closed. O elo fraco é operacional: IP de saída dinâmico e permissões de chave não verificáveis por API na Testnet.
3. **Negociação: segura?** Sim no perímetro atual (Testnet, 0,001 BTC, sem fundos reais). O que falta para produção é cap de notional por ordem, idempotência com `client_order_id` e reconciliação de posição — nenhuma delas é falha de segurança, são controles de risco de execução.

## Nota sobre o item B3 (KMS) nesta rodada

A auditoria foi reexecutada após a aplicação das políticas e **continua falhando**:

```
{"status": "FAILED", "reason": "DescribeKey falhou: ClientError (AccessDeniedException) na regiao us-east-2"}
EXIT=1
```

Tentei também introspectar o IAM do usuário `Manus-ZiaV17` para saber qual das duas políticas falta; `iam:ListUserPolicies` e `iam:ListAttachedUserPolicies` também retornam `AccessDenied`, então **não é possível determinar pelo lado do cliente** se a falha é a key policy (recurso) ou a IAM policy (identidade). As duas precisam estar aplicadas e corretas: a key policy autoriza o principal `arn:aws:iam::034926093592:user/Manus-ZiaV17` a `kms:DescribeKey`/`kms:Decrypt`/`kms:Encrypt`/`kms:GenerateDataKey`, e a IAM policy concede as mesmas ações ao usuário. Enquanto isso, B3 permanece **aberto** e a credencial de exchange continua resolvida por ambiente (permitido apenas fora de produção, por desenho).

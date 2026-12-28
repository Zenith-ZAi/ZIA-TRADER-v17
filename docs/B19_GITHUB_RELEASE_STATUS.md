# B19 — Status de Release no GitHub

Repositório `Zenith-ZAi/ZIA-TRADER-v17`, branch padrão `master`.

## 1. Linha do tempo

| Ref | SHA | CI no GitHub | Observação |
|---|---|---|---|
| `master` | `c47173b` | **FAILURE** (run 51409666065) | state-doc da B19.1 |
| tag `v17.0.0-b19.1-rc1` | `038a117` | **CANCELLED** (concorrência) | release consolidada B19.1 |
| `upgrade/b19-repository-consolidation` | `8f58e07`… | **SUCCESS** (run 52148194382): audit, test, secrets, frontend, container | PR #50 |

O primeiro run do PR (52147513329) teve só o job `container` vermelho: o nginx do frontend recusava iniciar sem resolver o upstream `api`. Corrigido com `resolver 127.0.0.11` e `proxy_pass $zia_api` (commit `8f58e07`).

## 2. Verificação das alegações de teste de `038a117`

O commit afirma "930 passed". Separando evidência de alegação:

| Alegação | Evidência real | Veredito |
|---|---|---|
| "930 passed" na suíte completa | Reproduzido no Sandbox (árvore com `models/` e `data/raw/` locais): 937 passed / 1 failed (teste novo, não existia no 038a117). No GitHub o job `test` **falhou** (5 failed, 15 errors): `dataset_missing` e `models/b12_candidates` ausentes. A execução de `038a117` no CI foi cancelada. | **Verdadeiro só localmente; não verificável no CI** |
| Job `secrets` | Falhou: checksum do gitleaks comparado com nome de arquivo diferente (`gitleaks.tar.gz` vs `gitleaks_8.30.1_linux_x64.tar.gz`); e varredura de histórico inteiro acusaria 15 achados antigos já triados | **Falso** |
| Frontend | Sem CI, sem build na imagem, contratos quebrados | **Não verificado** |
| Gates/live desligados | Verificado no E2E | Verdadeiro |

## 3. Causas-raiz e correções

1. **Datasets fora do Git**: `data/raw/` era ignorado; os arquivos `BTCUSDT/ETHUSDT-1h-2022-01_2025-11.csv.gz` (~0,8 MB cada, certificados por SHA-256 no manifesto) agora são versionados via negação no `.gitignore`.
2. **Modelos de 374 MB**: não entram no Git; os 2 testes B14 que exigiam `models/b12_candidates` ganharam marker `local_model_artifacts` e skip explícito.
3. **gitleaks**: asset com nome correto, checksum obrigatório, `gitleaks version` após extrair, e varredura restrita aos commits novos (`origin/<base>..HEAD` no PR, `before..after` no push), preservando o baseline triado.
4. **Frontend sem CI**: job `frontend` (npm ci, build, contrato estático) e smoke da imagem.
5. **Ações pinadas por SHA**: `actions/checkout`, `setup-python`, `setup-node@a0853c24544627f65ddf259abe73b1d18a591444` (v5), `upload/download-artifact`, `gitleaks` por versão + checksum.

## 4. Resultado da simulação local do CI

Job `test` em worktree limpa do HEAD da branch (sem `models/`, sem `data/raw` extra): **917 passed, 30 skipped, 0 failed** em 168 s. Suíte completa na árvore principal: 938 passed, 0 failed, 8 skipped, 1 deselected (seção 5).

## 5. Suíte completa final (árvore principal)

| Métrica | Valor |
|---|---|
| passed | 938 |
| failed | 0 |
| skipped | 8 |
| deselected | 1 |

## 6. Segurança da branch

Nenhum `.env`, chave, certificado TLS, dump ou credencial foi commitado; `deploy/tls` permanece `root:root 0700`; gitleaks roda como gate obrigatório no PR; live trading continua desabilitado (`LIVE=false` em compose e `.env.example`). Proteções de branch, secrets do repositório e permissões não foram alterados. PR #49 não foi fechado; nenhuma branch foi apagada; nenhum force push.

## 7. Rollback

Como a branch não altera `master`, o rollback é simplesmente não mesclar o PR. Se mesclado e for preciso reverter: `git revert -m 1 <merge-sha>` restaura `c47173b`; a tag `v17.0.0-b19.1-rc1` continua apontando para `038a117`. Imagens anteriores (`zia-trader:b18-sandbox`, imagem frontend legada) permanecem válidas via `APP_IMAGE`/`FRONTEND_IMAGE`.

## 8. PR

https://github.com/Zenith-ZAi/ZIA-TRADER-v17/pull/50 — aberto, não mesclado. PRs #35–#49 seguem abertos.

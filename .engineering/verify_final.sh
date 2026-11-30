#!/usr/bin/env bash
set -u
cd /home/ubuntu/zia
git checkout -q master
git pull -q --ff-only origin master
echo "--- master ---"
git log --oneline -3
echo "--- .env nunca versionado ---"
if git log --all --oneline -- .env | head -1 | grep -q .; then echo "ALERTA: .env no historico"; else echo "OK: .env fora do historico"; fi
git check-ignore -q .env && echo "OK: .env ignorado"
echo "--- arquivos sensiveis no worktree ---"
ls -l .env | awk '{print $1, $9}'
echo "--- suite rapida (homologacao) ---"
. .venv/bin/activate
python -m pytest -q tests/test_aws_kms_integration.py tests/test_exchange_credentials.py tests/test_ciphertext_store.py 2>&1 | tail -3
echo "--- PRs ---"
gh pr list --state merged --limit 3 --json number,mergeCommit --jq '.[] | "#\(.number) \(.mergeCommit.oid[0:7])"'

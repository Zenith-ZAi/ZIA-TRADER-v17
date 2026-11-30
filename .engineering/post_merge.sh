#!/usr/bin/env bash
set -u
cd /home/ubuntu/zia
git fetch -q origin
echo "--- master head ---"
git log --oneline origin/master -1
echo "--- tag ---"
git tag -f v0.2.0-eng-contracts-security 2bd5f41fbf4b666596ce94ca804c494526acad11
git push -f origin v0.2.0-eng-contracts-security 2>&1 | tail -2
echo "--- remote tag ---"
git ls-remote --tags origin v0.2.0-eng-contracts-security
echo "--- pr ---"
gh pr view 39 --json state,mergedAt,mergeCommit --jq '{state,mergedAt,merge:.mergeCommit.oid}'
echo "--- branch alive ---"
git ls-remote --heads origin fix/ai-model-contracts

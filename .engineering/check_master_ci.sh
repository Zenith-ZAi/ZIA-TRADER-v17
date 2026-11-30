#!/usr/bin/env bash
set -u
cd /home/ubuntu/zia
for i in $(seq 1 20); do
  sleep 15
  out="$(gh run list --branch master --limit 1 --json databaseId,status,conclusion,headSha,displayTitle 2>/dev/null)"
  echo "[poll $i] $out"
  if echo "$out" | grep -q '"conclusion":"success"'; then break; fi
  if echo "$out" | grep -q '"conclusion":"failure"'; then break; fi
done
echo "=== MASTER HEAD ==="
git fetch -q origin
git log --oneline origin/master -1
echo "=== PR STATE ==="
gh pr view 39 --json state,mergedAt,mergeCommit --jq '{state,mergedAt,merge:.mergeCommit.oid}'

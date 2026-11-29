#!/usr/bin/env bash
set -u
cd /home/ubuntu/zia
for i in $(seq 1 20); do
  sleep 15
  out="$(gh pr checks 39 2>&1)"
  echo "[poll $i]"
  echo "$out" | head -5
  if echo "$out" | grep -qi "no checks reported"; then
    continue
  fi
  if ! echo "$out" | grep -qi "pending\|in_progress\|queued"; then
    break
  fi
done
echo "=== FINAL CHECKS ==="
gh pr checks 39 || true
echo "=== MERGEABILITY ==="
gh pr view 39 --json mergeable,mergeStateStatus,headRefOid --jq '.'

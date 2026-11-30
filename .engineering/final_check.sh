#!/usr/bin/env bash
set -u
cd /home/ubuntu/zia
git checkout -q master
git pull -q --ff-only origin master
echo "--- master head ---"
git log --oneline -3
echo "--- status ---"
git status -sb | head -3
echo "--- runs master ---"
gh run list --branch master --limit 2 --json headSha,status,conclusion --jq '.[] | "\(.headSha[0:7]) \(.status) \(.conclusion)"'
echo "--- prs ---"
gh pr list --state merged --limit 2 --json number,title,mergeCommit --jq '.[] | "#\(.number) \(.mergeCommit.oid[0:7]) \(.title)"'
echo "--- tags ---"
git tag --list "v0.2*"

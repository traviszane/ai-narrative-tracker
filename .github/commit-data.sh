#!/usr/bin/env bash
# Commit and push what the nightly job wrote. Usage: .github/commit-data.sh "message"
# Bot commits skip the pre-commit test hook (--no-verify): code is tested on every push, and a test
# that trips on new data must never cost a night's data.
set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data/ briefings/
if git diff --cached --quiet; then
  echo "Nothing new."
  exit 0
fi
git commit --no-verify -m "$1"
for attempt in 1 2 3; do
  git pull --rebase && git push && exit 0
  sleep 10
done
exit 1

#!/usr/bin/env bash
# usage: alert.sh fail|ok   (needs GH_TOKEN and gh; optional SLACK_WEBHOOK_URL)
# fail: open ONE issue (and ping Slack) on the first failure, stay quiet on repeats.
# ok:   close the issue when the loop recovers.
set -euo pipefail
mode="${1:?usage: alert.sh fail|ok}"
label="loop-alert"
run_url="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-repo}/actions/runs/${GITHUB_RUN_ID:-0}"

slack() {
  [ -n "${SLACK_WEBHOOK_URL:-}" ] || return 0
  curl -sS -X POST -H 'Content-type: application/json' \
    --data "{\"text\":\"$1\"}" "$SLACK_WEBHOOK_URL" >/dev/null || true
}

gh label create "$label" --color D93F0B --description "Unattended loop is failing" --force >/dev/null 2>&1 || true
existing="$(gh issue list --label "$label" --state open --json number --jq '.[0].number // empty')"

if [ "$mode" = "fail" ]; then
  if [ -z "$existing" ]; then
    gh issue create --label "$label" --title "Unattended loop is failing" \
      --body "The scheduled loop check failed: $run_url"
    slack "LoopDesk loop is failing: $run_url"
  else
    echo "alert issue #$existing already open; not re-notifying"
  fi
else
  if [ -n "$existing" ]; then
    gh issue close "$existing" --comment "Recovered: $run_url"
    slack "LoopDesk loop recovered: $run_url"
  fi
fi

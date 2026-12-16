#!/usr/bin/env bash
# One tick of the unattended loop: POST /internal/loop (sweeps stuck tickets, reports health)
# and fail loudly if anything is unhealthy. Used by .github/workflows/loop.yml.
set -euo pipefail
if [ -z "${LOOP_URL:-}" ] || [ -z "${LOOP_TOKEN:-}" ]; then
  echo "::notice::LOOP_URL / LOOP_TOKEN secrets not set yet (deploy first); skipping"
  exit 0
fi

out="$(mktemp)"
code="$(curl -sS -o "$out" -w '%{http_code}' --max-time 60 \
  --retry 3 --retry-delay 10 --retry-all-errors \
  -X POST -H "X-Loop-Token: ${LOOP_TOKEN}" "${LOOP_URL%/}/internal/loop")" || {
  echo "::error::could not reach the service at ${LOOP_URL%/} (is it down?)"
  exit 1
}
body="$(cat "$out")"
echo "$body" | jq . 2>/dev/null || echo "$body"

if [ "$code" != "200" ]; then
  echo "::error::loop endpoint returned HTTP $code"
  exit 1
fi
if ! echo "$body" | jq -e '.ok == true' >/dev/null; then
  echo "::error::loop reported problems: $(echo "$body" | jq -c '.problems')"
  exit 1
fi
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  { echo "### Loop tick"; echo '```json'; echo "$body" | jq .; echo '```'; } >> "$GITHUB_STEP_SUMMARY"
fi
echo "loop healthy"

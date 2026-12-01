#!/usr/bin/env bash
# Step D: copy the local secrets into the GitHub repo's Actions secrets.
#
#   bash scripts/setup_secrets.sh
#
# Reads ~/.config/job-agent/.env (outside the repo) and the contact-stripped profile from
# `python -m jobagent profile`, then sets each secret with `gh secret set`, feeding the value
# on stdin. Values never appear on screen, in shell history or in command arguments: the
# script prints only "set NAME". It sets nothing if any required value is empty. Optional
# values (the Slack bot) are set when present and skipped when empty.
set -euo pipefail

REPO="ibrahimsaadqureshi/job-agent"
ENV_FILE="${JOBAGENT_HOME:-$HOME/.config/job-agent}/.env"
FROM_ENV=(GEMINI_API_KEY GOOGLE_SERVICE_ACCOUNT_JSON SHEET_ID SLACK_WEBHOOK_URL)
OPTIONAL=(SLACK_BOT_TOKEN SLACK_CHANNEL_ID)

cd "$(dirname "$0")/.."
if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python3; fi

command -v gh >/dev/null || { echo "error: the GitHub CLI (gh) is not installed" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "error: run 'gh auth login' first" >&2; exit 1; }
[ -f "$ENV_FILE" ] || { echo "error: $ENV_FILE not found" >&2; exit 1; }

# Print one value from the .env file (parsed the same way the app parses it).
read_env_value() {
  "$PY" -c '
import sys
from dotenv import dotenv_values
sys.stdout.write((dotenv_values(sys.argv[1]).get(sys.argv[2]) or "").strip())
' "$ENV_FILE" "$1"
}

# Read everything first, so a missing value stops the script before anything is set.
# (Plain indexed arrays: macOS ships bash 3.2, which has no associative arrays.)
NAMES=("${FROM_ENV[@]}" CANDIDATE_PROFILE)
VALUES=()
missing=()
for name in "${FROM_ENV[@]}"; do
  VALUES+=("$(read_env_value "$name")")
done
VALUES+=("$("$PY" -m jobagent profile 2>/dev/null || true)")
for i in "${!NAMES[@]}"; do
  [ -n "${VALUES[$i]}" ] || missing+=("${NAMES[$i]}")
done

if [ ${#missing[@]} -gt 0 ]; then
  echo "error: empty, nothing was set: ${missing[*]}" >&2
  exit 1
fi

for i in "${!NAMES[@]}"; do
  printf '%s' "${VALUES[$i]}" | gh secret set "${NAMES[$i]}" --repo "$REPO" >/dev/null
  echo "set ${NAMES[$i]}"
done
for name in "${OPTIONAL[@]}"; do
  value="$(read_env_value "$name")"
  if [ -n "$value" ]; then
    printf '%s' "$value" | gh secret set "$name" --repo "$REPO" >/dev/null
    echo "set $name"
  else
    echo "skipped $name (empty in $ENV_FILE)"
  fi
done
unset VALUES value
echo "Done. Check the names (never the values) with: gh secret list --repo $REPO"

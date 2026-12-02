#!/bin/zsh
# Weekly launchd entry (com.dannys.docoloco-purge). launchd has no shell env, so take the URI from .zshrc.
eval "$(grep -m1 '^export MONGODB_STAGING_URI=' ~/.zshrc)"
SLACK_TOKEN=$(grep -o 'xoxb-[A-Za-z0-9-]*' ~/.claude/.claude.local.md | head -1)
SLACK_CHANNEL=C0BJ8RKT7B7 # #dannys-test

cd "$(dirname "$0")"
out=$(../venv/bin/python purge.py --apply 2>&1)
code=$?
echo "$out"

[[ $code -eq 0 ]] && title=":broom: docoloco-user staging purge done" || title=":x: docoloco-user staging purge FAILED (exit $code)"
body=$(jq -n --arg c "$SLACK_CHANNEL" --arg t "$title"$'\n```'"$out"'```' '{channel:$c, text:$t}')
curl -s -X POST -H "Authorization: Bearer $SLACK_TOKEN" -H "Content-Type: application/json; charset=utf-8" \
  -d "$body" https://slack.com/api/chat.postMessage | jq -r 'if .ok then "slack: posted" else "slack: " + .error end'
exit $code

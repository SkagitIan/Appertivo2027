#!/bin/sh
# Run interactively via Railway SSH. Never put device codes into service logs.
set -eu
umask 077
test "${RAILWAY_VOLUME_MOUNT_PATH:-}" = /data
export CODEX_HOME=/data/codex
unset GH_TOKEN REPAIR_QUEUE_TOKEN
cd /app
./node_modules/.bin/codex login --device-auth
./node_modules/.bin/codex cloud list --json > /dev/null
echo "Codex Cloud account check passed."
./node_modules/.bin/codex cloud list --limit 20 --json | python3 -c '
import json, sys
for label, identifier in sorted({(str(t.get("environment_label")), str(t.get("environment_id"))) for t in json.load(sys.stdin)["tasks"]}):
    print(label, identifier)
'

#!/bin/sh
set -eu
umask 077
test "${RAILWAY_VOLUME_MOUNT_PATH:-}" = /data
export CODEX_HOME=/data/codex
unset GH_TOKEN REPAIR_QUEUE_TOKEN
cd /app
for dir in /mise/installs/node/*/bin; do export PATH="$dir:$PATH"; done
./node_modules/.bin/codex login --device-auth
./node_modules/.bin/codex login status

#!/bin/sh
set -eu
cd "$(dirname "$0")"
bundle=$(mktemp -d)
cp package.json package-lock.json worker.py login.sh ../repair_queue.py "$bundle/"
railway up "$bundle" --path-as-root --service codex-repair-runner --environment development --detach

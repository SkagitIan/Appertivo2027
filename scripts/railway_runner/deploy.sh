#!/bin/sh
set -eu
cd "$(dirname "$0")"
bundle=$(mktemp -d)
cp package.json package-lock.json worker.py runtime.py isolated.py local_fix.py login.sh ../../requirements.txt ../repair_queue.py "$bundle/"
mv "$bundle/requirements.txt" "$bundle/test-dependencies.txt"
chmod 644 "$bundle"/*
railway up "$bundle" --path-as-root --service codex-repair-runner --environment development --detach

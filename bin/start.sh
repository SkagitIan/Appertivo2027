#!/usr/bin/env bash
# Railway start: run the web server and the background job worker in one service.
# If either process exits, stop the other and exit non-zero so Railway restarts the service.
set -uo pipefail

# Jobs mostly wait on provider APIs (Outscraper can take minutes), so run many at once (the database allows plenty of connections for 16).
python manage.py procrastinate worker --concurrency "${WORKER_CONCURRENCY:-16}" &
worker=$!
gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers "${WEB_CONCURRENCY:-2}" --timeout 60 &
web=$!

trap 'kill -TERM "$worker" "$web" 2>/dev/null' TERM INT
wait -n "$worker" "$web"
status=$?
kill -TERM "$worker" "$web" 2>/dev/null
wait
exit "$status"

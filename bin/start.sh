#!/usr/bin/env bash
set -eu
exec gunicorn splash:application

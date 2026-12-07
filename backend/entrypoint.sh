#!/usr/bin/env sh
set -e

if [ "$#" -gt 0 ]; then
    exec "$@"
fi
exec python -m shrunk.start

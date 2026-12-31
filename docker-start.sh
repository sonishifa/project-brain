#!/bin/sh
# Hosts often attach the disk owned by root. Fix that, then stop being root.
set -e
if [ "$(id -u)" = 0 ]; then
    chown -R brain:brain /data
    exec setpriv --reuid=brain --regid=brain --init-groups "$0"
fi
exec /app/.venv/bin/brain serve --host 0.0.0.0 --port "${PORT:-4747}" --db /data/brain.db

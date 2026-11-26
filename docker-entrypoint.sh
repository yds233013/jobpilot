#!/bin/sh
# Start as root just long enough to give the (root-owned) Railway volume to the app user,
# then run the app as uid 10001. JOBPILOT_RUN_AS_ROOT=1 skips the drop (escape hatch).
set -eu
DATA="${JOBPILOT_DATA:-/data}"
if [ "$(id -u)" = "0" ] && [ "${JOBPILOT_RUN_AS_ROOT:-0}" != "1" ]; then
    mkdir -p "$DATA"
    chown -R 10001:10001 "$DATA"
    chmod 700 "$DATA"
    exec setpriv --reuid=10001 --regid=10001 --clear-groups --inh-caps=-all -- "$@"
fi
exec "$@"

#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# A version probe must not touch the bind mount.
if [[ $# == 0 && ${ARRPORTER_PUBLISH_HOOKS:-true} == true ]]; then
    python3 -IB /app/scripts/publish_hooks.py
fi
exec python3 -IBu /app/sonarr/recovery_ui.py "$@"

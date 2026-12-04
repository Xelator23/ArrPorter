#!/usr/bin/env bash
# Native Linux worker. It runs in the same filesystem context as the import hook.
set -Eeuo pipefail
umask 077
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec python3 -B "$HERE/../scripts/auto_cleanup.py" "$@"

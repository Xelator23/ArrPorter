#!/usr/bin/env bash
# Run one cleanup pass in the same Linux environment as the import hook.
set -Eeuo pipefail
umask 077
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
APP=${1:-}
MODE=${2:---check}
if (($# > 2)) || [[ "$APP" != radarr && "$APP" != sonarr ]] ||
   [[ "$MODE" != --check && "$MODE" != --apply ]]; then
    echo 'Aufruf: run-local.sh radarr|sonarr [--check|--apply]' >&2
    exit 2
fi
source "$HERE/../scripts/load-config.sh" "$HERE/$APP" cleanup
if [[ ${ARRPORTER_AUTOMATIC:-false} == true ]]; then
    enabled_key="${APP^^}_AUTO_CLEANUP"
    [[ ${!enabled_key:-false} == true && ${DRY_RUN:-true} == false &&
       "$TRANSIT_BASE" == "${ARRPORTER_EXPECTED_TRANSIT:-}" ]] || {
        echo 'Cleanup beendet: Automatik deaktiviert, Probelauf aktiv oder Transitpfad geändert.'
        exit 1
    }
fi
[[ ${UPPOLLO_LOG_DIR:-} == /* && -d "$UPPOLLO_LOG_DIR" && -r "$UPPOLLO_LOG_DIR" ]] || {
    echo 'ERROR: UPPOLLO_LOG_DIR muss ein lesbarer absoluter Logpfad in dieser Umgebung sein.' >&2
    exit 1
}
[[ ${TRANSIT_BASE:-} == /* && "$TRANSIT_BASE" != / ]] || {
    echo 'ERROR: TRANSIT_BASE muss ein absoluter Unterordner sein.' >&2
    exit 1
}
mkdir -p -- "$TRANSIT_BASE/_state"
export UPPOLLO_LOG_DIR
export ARRPORTER_CLEANUP_LOCAL=true
export ARRPORTER_EXPECTED_TRANSIT="$TRANSIT_BASE"
export ARRPORTER_CLEANUP_LOCK="$TRANSIT_BASE/_state/.auto-cleanup.lock"
exec bash "$HERE/$APP/auto-cleanup-unraid.sh" "$MODE"

#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# Pin this invocation to one physical release even if config/live changes.
unset CDPATH
HERE=$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} == --version ]]; then printf 'ArrPorter v%s\n' "$(<"$HERE/../VERSION")"; exit 0; fi
if (( EUID == 0 )) && [[ ${HERE%/*} =~ /versions/[0-9]+\.[0-9]+\.[0-9]+-[0-9a-f]{16}$ ]]; then
    echo 'ERROR: Veröffentlichte Hooks nur als Dienstbenutzer ohne Root-Rechte ausführen.' >&2
    exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
source "$HERE/../scripts/load-config.sh" "$HERE"
[[ "$ARRPORTER_ENABLED" == true ]] || { echo 'SKIP: Instanz deaktiviert.'; exit 0; }
export SONARR_EXTRAS_ONLY=${SONARR_EXTRAS_ONLY-false}
export SONARR_PACK_RECOVERY=${SONARR_PACK_RECOVERY-manual}
export SONARR_PACK_RECOVERY_DELAY=${SONARR_PACK_RECOVERY_DELAY-600}
case "$SONARR_EXTRAS_ONLY" in
    true)
        export TRANSIT_BASE DRY_RUN BLACKHOLE_BASE
        exec python3 -B "$HERE/sonarr_uppollo.py" "$@"
        ;;
    false) ;;
    *) echo 'ERROR: SONARR_EXTRAS_ONLY muss true oder false sein.' >&2; exit 1 ;;
esac
if [[ ${ARRPORTER_INSTANCE:-sonarr} == sonarr ]]; then
    source "$HERE/filters.conf"
else
    source "$FILTER_CONFIG"
fi
for cmd in python3 jq; do command -v "$cmd" >/dev/null || { echo "ERROR: $cmd fehlt" >&2; exit 1; }; done
export SONARR_URL SONARR_API_KEY UPPOLLO_URL API_KEY QBIT_URL QBIT_USER QBIT_PASS TRANSIT_BASE DRY_RUN
export BLACKHOLE_BASE SPECIAL_GROUP
export CLIENT_UPLOAD_BASE CLIENT_SPECIAL_BASE
export AUTO_CLEANUP=${SONARR_AUTO_CLEANUP:-false}
export XREL_CHECK=${XREL_CHECK:-true}
export SRRDB_CHECK=${SRRDB_CHECK:-true}
[[ "$XREL_CHECK" == true || "$XREL_CHECK" == false ]] || { echo 'ERROR: XREL_CHECK muss true oder false sein.' >&2; exit 1; }
export FILTERS_JSON=$(
  {
    for tag in "${!ALLOWED_TAGS[@]}"; do printf 'tag\t%s\t%s\n' "$tag" "${ALLOWED_TAGS[$tag]}"; done
    for res in "${!ALLOWED_RESOLUTIONS[@]}"; do printf 'resolution\t%s\t%s\n' "$res" "${ALLOWED_RESOLUTIONS[$res]}"; done
    for group in "${EXCLUDED_GROUPS[@]}"; do printf 'group\t%s\n' "$group"; done
    for group in "${NFO_REQUIRED_GROUPS[@]}"; do printf 'nfo\t%s\n' "$group"; done
    for indexer in "${EXCLUDED_INDEXERS[@]}"; do printf 'indexer\t%s\n' "$indexer"; done
  } | jq -Rn '[inputs | split("\t")]'
)
exec python3 -B "$HERE/sonarr_uppollo.py" "$@"

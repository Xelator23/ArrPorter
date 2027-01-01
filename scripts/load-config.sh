#!/usr/bin/env bash
# Source with the application directory and optional "cleanup" mode.
# Run in the caller's shell so existing Bash configuration files keep their semantics.
set +x
arr_dir=$1
arr_app=${arr_dir##*/}
arr_mode=${2:-import}
case "$arr_app" in radarr|sonarr) ;; *) echo 'ERROR: Unbekannter Dienst.' >&2; return 1;; esac
arr_id=${ARRPORTER_INSTANCE:-$arr_app}
if [[ "$arr_id" != "$arr_app" ]]; then
    [[ "$arr_id" =~ ^${arr_app}-[a-z0-9][a-z0-9-]{0,39}$ && -z ${UPPOLLO_CONFIG:-} ]] || {
        echo 'ERROR: Instanz und Dienst passen nicht zusammen oder UPPOLLO_CONFIG ist gesetzt.' >&2; return 1;
    }
    export ARRPORTER_INSTANCE="$arr_id"
fi
if [[ "$arr_mode" == cleanup || "$arr_mode" == worker ]]; then
    arr_shared="$arr_dir/../../arrporter.conf"
    arr_legacy="$arr_dir/cleanup.conf"
else
    arr_shared="$arr_dir/../arrporter.conf"
    arr_legacy="${UPPOLLO_CONFIG:-$arr_dir/uppollo.conf}"
fi
if [[ "$arr_mode" == import && -n ${UPPOLLO_CONFIG:-} ]]; then
    source "$arr_legacy" || return 1
elif [[ -e "$arr_shared" || -L "$arr_shared" ]]; then
    source "$arr_shared" || return 1
    arr_file=$(realpath -e -- "$arr_shared") || return 1
    arr_profiles="${arr_file%/*}/instances"
    arr_main_base="${arr_app^^}_TRANSIT_BASE"
    arr_main_base=${!arr_main_base:-}
    if [[ "$arr_id" != "$arr_app" ]]; then
        arr_profile="$arr_profiles/$arr_id"
        [[ -d "$arr_profiles" && ! -L "$arr_profiles" && -d "$arr_profile" && ! -L "$arr_profile" &&
           -f "$arr_profile/settings.conf" && ! -L "$arr_profile/settings.conf" &&
           -O "$arr_profile/settings.conf" ]] || {
            echo 'ERROR: Instanz fehlt oder ist nicht im Besitz des Dienstkontos.' >&2; return 1;
        }
        # A partial profile must never borrow another instance's credentials,
        # live flag, recovery settings, filters, download or transit paths.
        unset RADARR_URL RADARR_API_KEY RADARR_BLACKHOLE_BASE RADARR_ENABLED RADARR_NAME
        unset SONARR_URL SONARR_API_KEY BLACKHOLE_BASE SONARR_ENABLED SONARR_NAME
        unset RADARR_DRY_RUN RADARR_AUTO_CLEANUP SONARR_DRY_RUN SONARR_AUTO_CLEANUP
        unset SONARR_EXTRAS_ONLY SONARR_PACK_RECOVERY SONARR_PACK_RECOVERY_DELAY
        unset RADARR_FILTER_CONFIG FILTER_CONFIG "${arr_app^^}_TRANSIT_BASE"
        source "$arr_profile/settings.conf" || return 1
        FILTER_CONFIG="$arr_profile/filters.conf"
        unset RADARR_FILTER_CONFIG
        if [[ "$arr_mode" == import && ! ( "$arr_app" == sonarr && ${SONARR_EXTRAS_ONLY:-} == true ) ]]; then
            [[ -f "$FILTER_CONFIG" && ! -L "$FILTER_CONFIG" && -O "$FILTER_CONFIG" ]] || {
                echo 'ERROR: Instanzfilter fehlen oder sind ungültig.' >&2; return 1;
            }
        fi
    fi
    source "$(dirname -- "${BASH_SOURCE[0]}")/select-service.sh" "$arr_app" || return 1
    if [[ -e "$arr_profiles" || -L "$arr_profiles" ]]; then
        # Inspect only literal transit assignments from sibling profiles.
        # Never execute another instance's configuration to check a path.
        python3 -IB - "$arr_profiles" "$arr_id" "$TRANSIT_BASE" "$arr_main_base" <<'PY' || return 1
from pathlib import Path
import re
import shlex
import sys

profiles, active, raw, original = sys.argv[1:]
base = Path(raw).resolve()
root = Path(profiles)
if root.is_symlink() or not root.is_dir():
    sys.exit('ERROR: Ungültiger Instanzordner.')

def distinct(value):
    other = Path(value).resolve()
    if other.is_relative_to(base) or base.is_relative_to(other):
        sys.exit('ERROR: Jede Instanz braucht einen eigenen, getrennten Transitordner.')

if '-' in active and original:
    distinct(original)
for folder in root.iterdir():
    match = re.fullmatch(r'(radarr|sonarr)-[a-z0-9][a-z0-9-]{0,39}', folder.name.removeprefix('.archived-'))
    if not match or folder.name == active:
        continue
    conf = folder / 'settings.conf'
    if folder.is_symlink() or conf.is_symlink() or not conf.is_file():
        continue
    key = match[1].upper() + '_TRANSIT_BASE='
    with conf.open(encoding='utf-8') as stream:
        for line in stream:
            if not re.match(r'^\s*(?:export\s+)?' + key, line):
                continue
            try:
                parts = shlex.split(line, comments=True)
            except ValueError:
                sys.exit('ERROR: Ungültiger Transitpfad in den Instanzeinstellungen.')
            distinct(parts[-1].removeprefix(key))
PY
    fi
else
    [[ "$arr_id" == "$arr_app" ]] || { echo 'ERROR: Instanzen benötigen arrporter.conf.' >&2; return 1; }
    source "$arr_legacy" || return 1
fi
arr_enabled="${arr_app^^}_ENABLED"
ARRPORTER_ENABLED=${!arr_enabled-true}
[[ "$ARRPORTER_ENABLED" == true || "$ARRPORTER_ENABLED" == false ]] || {
    echo "ERROR: $arr_enabled muss true oder false sein." >&2; return 1;
}
if [[ "$arr_mode" == cleanup || "$arr_mode" == worker ]]; then
    if [[ "$arr_mode" == cleanup ]]; then
        [[ "$ARRPORTER_ENABLED" == true ]] || { echo 'ERROR: Instanz deaktiviert.' >&2; return 1; }
        [[ -z ${ARRPORTER_EXPECTED_TRANSIT:-} || "$TRANSIT_BASE" == "$ARRPORTER_EXPECTED_TRANSIT" ]] || {
            echo 'ERROR: Transitpfad wurde geändert.' >&2; return 1;
        }
    fi
    unset API_KEY RADARR_API_KEY SONARR_API_KEY
    CLIENT_UPLOAD_BASE=${CLIENT_UPLOAD_BASE:-/data/torrents/upload}
    CLIENT_SPECIAL_BASE=${CLIENT_SPECIAL_BASE:-/data/torrents/special}
    SPECIAL_GROUP=${SPECIAL_GROUP:-}
fi
unset arr_app arr_dir arr_mode arr_shared arr_legacy arr_radarr arr_sonarr
unset arr_id arr_enabled arr_file arr_profiles arr_profile arr_main_base

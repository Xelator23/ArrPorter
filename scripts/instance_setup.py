#!/usr/bin/env python3
"""Create an isolated ArrPorter instance, also usable in script-only installations."""
import argparse
import os
from pathlib import Path
import re
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HOOK = {'radarr': 'radarr-import-chain.sh', 'sonarr': 'sonarr-uppollo.sh'}
EXTRA = re.compile(r'(radarr|sonarr)-[a-z0-9][a-z0-9-]{0,39}')


def service_of(identifier):
    if isinstance(identifier, str):
        if identifier in HOOK:
            return identifier
        if match := EXTRA.fullmatch(identifier):
            return match[1]
    raise ValueError('Ungültige Instanz-ID.')


def private_directory(path):
    if path.resolve() != path or not path.is_dir() or (os.name == 'posix' and
            (path.stat().st_uid != os.geteuid() or stat.S_IMODE(path.stat().st_mode) != 0o700)):
        raise ValueError('Instanzordner und Rechte prüfen (Dienstkonto, 0700).')


def entrypoint(identifier):
    service = service_of(identifier)
    # Pin this specific ID. Moving a profile into the archive invalidates its entrypoint.
    return ("""#!/usr/bin/env bash
set -Eeuo pipefail
unset CDPATH UPPOLLO_CONFIG FILTER_CONFIG
here=$(cd -P -- "$(dirname -- "$0")" && pwd)
base=$(cd -P -- "$here/../.." && pwd)
[[ "$here" == "$base/instances/@id" ]] || exit 1
export ARRPORTER_INSTANCE='@id'
if [[ -L "$base/live" ]]; then
    root=$(realpath -e -- "$base/live")
    [[ "$root" == "$base/versions/"* ]] || exit 1
elif [[ -f "$base/@hook" ]]; then
    root=$base
else
    root=$(cd -P -- "$base/.." && pwd)
    [[ "$root/arrporter.conf" -ef "$base/arrporter.conf" ]] || exit 1
fi
[[ "$root/arrporter.conf" -ef "$base/arrporter.conf" ]] || exit 1
grep -q 'ARRPORTER_INSTANCE' "$root/scripts/load-config.sh" || {
    echo 'ArrPorter-Skripte unterstützen keine Instanzen. Update prüfen.' >&2
    exit 1
}
exec bash "$root/@hook" "$@"
""".replace('@id', identifier).replace('@hook', service + '/' + HOOK[service])).encode()


def create(directory, identifier, settings, filters):
    service = service_of(identifier)
    if identifier in HOOK:
        raise ValueError('Die Standardinstanz ist bereits vorhanden.')
    profiles = directory / 'instances'
    profiles.mkdir(mode=0o700, exist_ok=True)
    private_directory(profiles)
    destination = profiles / identifier
    if os.path.lexists(destination) or os.path.lexists(profiles / ('.archived-' + identifier)):
        raise ValueError('Diese Instanz-ID ist bereits belegt oder archiviert.')
    # An interrupted setup is inert. Only a complete directory is published.
    staging = Path(tempfile.mkdtemp(dir=profiles, prefix='.new-'))
    for filename, body in (('settings.conf', settings), ('filters.conf', filters),
                           (HOOK[service], entrypoint(identifier))):
        with (staging / filename).open('xb') as stream:
            stream.write(body)
            stream.flush()
            os.fchmod(stream.fileno(), 0o700 if filename.endswith('.sh') else 0o600)
            os.fsync(stream.fileno())
    private_directory(profiles)
    if os.path.lexists(destination):
        raise ValueError('Diese Instanz-ID ist schon vergeben.')
    staging.rename(destination)
    return destination / HOOK[service]


def main():
    parser = argparse.ArgumentParser(description='Zusätzliche ArrPorter-Instanz anlegen, z. B. radarr-4k.')
    parser.add_argument('id')
    args = parser.parse_args()
    if os.name != 'posix' or os.geteuid() == 0:
        parser.error('Unter Linux als Dienstbenutzer aufrufen.')
    os.umask(0o077)
    config = (ROOT / 'arrporter.conf').resolve(strict=True).parent
    if config not in (ROOT, ROOT / 'config') or not (config / 'arrporter.conf').is_file():
        parser.error('Gemeinsame Konfiguration prüfen.')
    service = service_of(args.id)
    prefix = service.upper()
    lines = [f"{prefix}_NAME='{args.id}'", f'{prefix}_ENABLED=false', f"{prefix}_URL=''",
             f"{prefix}_API_KEY=''", f"{prefix}_TRANSIT_BASE='/data/arrporter-transit/{args.id}'",
             f'{prefix}_DRY_RUN=true', f'{prefix}_AUTO_CLEANUP=false']
    if service == 'sonarr':
        lines += ["BLACKHOLE_BASE=''", 'SONARR_EXTRAS_ONLY=false', 'SONARR_PACK_RECOVERY=manual',
                  'SONARR_PACK_RECOVERY_DELAY=600']
    else:
        lines += ["RADARR_BLACKHOLE_BASE=''"]
    path = create(config, args.id, ('\n'.join(lines) + '\n').encode(),
                  (ROOT / service / 'filters.conf.example').read_bytes())
    print(f'{path.parent}/settings.conf und filters.conf prüfen. Zum Aktivieren {prefix}_ENABLED=true setzen.')
    print(f'Skript für {service.capitalize()}: {path}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None

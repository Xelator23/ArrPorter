#!/usr/bin/env bash
# Full integration test of the packaged UI on a disposable Linux CI runner.
set -Eeuo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $EUID -ne 0 ]] || { echo 'Only on a disposable non-root CI runner.' >&2; exit 1; }
cd "$(dirname "$0")/.."
node --check sonarr/web/app.js
version=$(<VERSION)
python3 -B scripts/package.py
(cd dist && sha256sum --check SHA256SUMS)
testroot=$(mktemp -d)
trap 'rm -rf -- "$testroot"' EXIT
for kind in scripts unraid compose uv; do
    mkdir "$testroot/$kind"
    tar -xf "dist/ArrPorter-v$version-$kind.tar.gz" -C "$testroot/$kind"
    (
        cd "$testroot/$kind/arrporter"
        [[ $(bash sonarr/sonarr-uppollo.sh --version) == "ArrPorter v$version" ]]
        [[ $(bash radarr/radarr-import-chain.sh --version) == "ArrPorter v$version" ]]
        [[ ! -e arrporter.conf && -f sonarr/pack_recovery.py && -f upload_cleanup/run-local.sh ]]
        if [[ $kind == scripts ]]; then
            [[ ! -e sonarr/web && ! -e sonarr/recovery_ui.py && ! -e sonarr/ui_sources.py && ! -e Dockerfile ]]
        else
            [[ $(python3 -IB sonarr/recovery_ui.py --version) == "ArrPorter v$version" ]]
        fi
        if [[ $kind == unraid ]]; then
            bash -n deploy/unraid/install.sh
            python3 -c 'from xml.etree import ElementTree as E; xml=E.parse("deploy/unraid/ArrPorter.xml"); assert xml.findtext("Icon").endswith(".png") and xml.findtext("WebUI").startswith("http://")'
        fi
    )
done
cd "$testroot/compose/arrporter"
export COMPOSE_PROJECT_NAME="arrporter-test-$$"
printf 'services:\n  ui:\n    image: %s:ci\n' "$COMPOSE_PROJECT_NAME" > compose.override.yaml
cp arrporter.conf.example arrporter.conf
cp sonarr/filters.conf.example sonarr/filters.conf
cp radarr/filters.conf.example radarr/filters.conf
echo "API_TEST_SENTINEL='do-not-export-this'" >>arrporter.conf
export ARRPORTER_DATA="$testroot/data" ARRPORTER_HOST=127.0.0.1 ARRPORTER_PORT=18781
export ARRPORTER_UID="$(id -u)" ARRPORTER_GID="$(id -g)"
mkdir -p "$ARRPORTER_DATA"/arrporter-transit/{radarr,sonarr}/{_state,_events,_logs}
bash scripts/prepare-ui.sh "$ARRPORTER_UID:$ARRPORTER_GID"
docker compose config -q
cleanup_check() {
    docker compose logs --tail 8 ui || true
    docker compose down --timeout 3 --rmi all || true
    rm -rf -- "$testroot"
}
trap cleanup_check EXIT
docker compose up -d --build
docker compose exec -T ui sh -ec 'test -L /app/arrporter.conf && test -L /app/sonarr/filters.conf && test ! -e /app/.env'
python3 - <<'PY'
import json
import os
from urllib.request import urlopen, Request
import time
from pathlib import Path

origin = 'http://127.0.0.1:18781'
for attempt in range(60):
    try:
        if urlopen(origin+'/healthz',timeout=1).status == 200:
            break
    except OSError:
        time.sleep(0.5)
else:
    raise SystemExit('Health check failed')
for path in ('/', '/icon.png', '/app.js', '/style.css'):
    assert urlopen(origin+path).status == 200
raw = urlopen(origin+'/api/jobs').read()
assert b'do-not-export-this' not in raw
data = json.loads(raw)
assert not data['warnings'], data['warnings']
assert data['canSetMode'] and data['mode'] == 'manual' and data['dryRun']
assert all(data['settings'][s]['editable'] for s in ('radarr','sonarr','general'))
assert all(data['activity']['services'][s]['available'] for s in ('radarr','sonarr'))
def post(**payload):
    request = Request(origin+'/api/action', data=json.dumps(payload).encode(),
                      headers={'Origin': origin, 'X-CSRF-Token': data['csrf'], 'Content-Type': 'application/json'})
    assert urlopen(request).status == 200
post(action='settings',section='general',version=data['settings']['general']['version'],values={'CLEANUP_INTERVAL': 900})
post(action='mode',mode='off')
post(action='settings',section='radarr',version=data['settings']['radarr']['version'],values={'EXCLUDED_GROUPS':['TEST']})
assert 'CLEANUP_INTERVAL=900' in Path('arrporter.conf').read_text()
assert 'do-not-export-this' in Path('arrporter.conf').read_text()
assert 'SONARR_PACK_RECOVERY=off' in Path('arrporter.conf').read_text()
assert 'TEST' in Path('radarr/filters.conf').read_text()
assert json.loads(urlopen(origin+'/api/jobs').read())['mode']=='off'
base = Path(os.environ['ARRPORTER_DATA']) / 'arrporter-transit'
for prefix, name in [('a','JDownloader'), ('b','FTP'), ('c','')]:
    path = base / 'radarr' / '_logs' / (prefix * 64 + '.log')
    path.write_text('Quelle: blackhole; Client-Typ: usenet blackhole\nClient-Name: ' + name + '\n')
rules = data['sources']['items'] + [dict(kind='client',match='jdownloader',name='OCH'),
                                   dict(kind='client',match='FTP',name='FTP-Import')]
post(action='sources',version=data['sources']['version'],items=rules)
assert json.loads(Path('config/sources.json').read_text())['items'] == rules
saved = json.loads(urlopen(origin+'/api/jobs').read())
names = {job['job'][0]: rules[job['sourceIndex']]['name'] for job in saved['activity']['jobs']}
assert names == {'a':'OCH','b':'FTP-Import','c':'Blackhole'}, names
post(action='sources', version=saved['sources']['version'], items=[])
cleared = json.loads(urlopen(origin+'/api/jobs').read())
assert cleared['sources']['items'] == [] and len(cleared['activity']['jobs']) == 3
assert all(job['sourceIndex'] == -1 for job in cleared['activity']['jobs'])
print('PASS: independent Blackholes, legacy logs, durable source settings, jobs retained')
print('PASS: isolated HTTP UI, shared config, recovery modes, filters and packaged scripts')
PY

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
        (cd scripts && python3 -B -c 'import srrdb_check, srrdb_lookup, subtitle_check, nfo_repair')
        (cd radarr && python3 -B -c 'import radarr_release')
        if [[ $kind == scripts ]]; then
            [[ ! -e sonarr/web && ! -e sonarr/recovery_ui.py && ! -e sonarr/ui_sources.py && ! -e Dockerfile ]]
            [[ ! -e sonarr/ui_logs.py && ! -e sonarr/ui_radarr.py && ! -e scripts/publish_hooks.py ]]
            [[ ! -e sonarr/ui_profiles.py && ! -e sonarr/ui_media.py && ! -e sonarr/ui_srrdb.py && ! -e sonarr/ui_services.py ]]
            bash scripts/initialize.sh
            if bash scripts/initialize.sh; then exit 1; fi
            python3 -IB scripts/instance_setup.py sonarr-anime
            [[ $(instances/sonarr-anime/sonarr-uppollo.sh --version) == "ArrPorter v$version" ]]
            sonarr_eventtype=Test instances/sonarr-anime/sonarr-uppollo.sh | grep -q 'deaktiviert'
        else
            [[ -f sonarr/ui_srrdb.py && -f sonarr/ui_services.py && $(python3 -IB sonarr/recovery_ui.py --version) == "ArrPorter v$version" ]]
            [[ -f sonarr/web/service-icons/README.md && -f sonarr/web/service-icons/LICENSE-upPollo.txt ]]
        fi
        if [[ $kind == unraid ]]; then
            bash -n deploy/unraid/install.sh
            grep -q '<Repository>ghcr.io/xelator23/arrporter:latest</Repository>' deploy/unraid/ArrPorter.xml
            if grep -q -- '--pull=never' deploy/unraid/ArrPorter.xml; then exit 1; fi
            python3 -c 'from xml.etree import ElementTree as E; xml=E.parse("deploy/unraid/ArrPorter.xml"); assert xml.findtext("Icon").endswith(".png") and xml.findtext("WebUI").startswith("http://")'
        fi
    )
done
# Never run code from the old version. Use its tracked files as upgrade input.
mkdir "$testroot/old"
git archive --format=tar 1429820717b93a64075f458f04ae3ed3fac52f17 | tar -xf - -C "$testroot/old"
cd "$testroot/compose/arrporter"
export COMPOSE_PROJECT_NAME="arrporter-test-$$"
printf 'services:\n  ui:\n    image: %s:ci\n    build: .\n    pull_policy: build\n' "$COMPOSE_PROJECT_NAME" > compose.override.yaml
bash scripts/initialize.sh
echo "API_TEST_SENTINEL='do-not-export-this'" >>arrporter.conf
export ARRPORTER_DATA="$testroot/data" ARRPORTER_HOST=127.0.0.1 ARRPORTER_PORT=18781
export ARRPORTER_UID="$(id -u)" ARRPORTER_GID="$(id -g)"
mkdir -p "$ARRPORTER_DATA"/arrporter-transit/{radarr,sonarr}/{_state,_events,_logs}
bash scripts/prepare-ui.sh "$ARRPORTER_UID:$ARRPORTER_GID"
# Install the actual 1.3.6 hook contents on the disposable bind mount.
# Build the old layout independently of the publisher's upgrade logic.
python3 -B - "$testroot/old" <<'PY'
import os, sys
from pathlib import Path
from scripts import publish_hooks as hooks

os.umask(0o077)
config = Path('config')
files = {name: (Path(sys.argv[1]) / name).read_bytes() for name in hooks.FILES_1_3_4}
old = config / 'versions' / hooks.release_name(files)
old.mkdir(parents=True, mode=0o700)
for directory in hooks.DIRS:
    (old / directory).mkdir(mode=0o700)
for name, data in files.items():
    path = old / name
    path.write_bytes(data)
    path.chmod(hooks.mode(name))
for name, target in hooks.LINKS.items():
    (old / name).symlink_to(target)
(config / 'live').symlink_to(old.relative_to(config))
PY
previous=$(readlink config/live)
[[ $previous == versions/1.3.6-32c2aa025effe9c1 && -f config/live/scripts/nfo_repair.py ]]
[[ -f config/live/scripts/srrdb_lookup.py && -f config/live/radarr/radarr_release.py ]]
cp -a -- "config/$previous" "$testroot/previous-hooks"
docker compose -f compose.yaml config --images | grep -Fx ghcr.io/xelator23/arrporter:latest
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
for path in ('/', '/icon.png', '/arrporter-logo.png', '/app.js', '/style.css',
             '/service-radarr.png', '/service-sonarr.png', '/service-uppollo.svg', '/service-qbit.png'):
    assert urlopen(origin+path).status == 200
raw = urlopen(origin+'/api/jobs').read()
assert b'do-not-export-this' not in raw
data = json.loads(raw)
def revision():
    response = json.loads(urlopen(origin + '/api/changes').read())
    assert set(response) == {'revision'}
    return response['revision']
assert revision() == data['revision']
assert not data['warnings'], data['warnings']
assert data['canSetMode'] and data['mode'] == 'manual' and data['dryRun']
assert all(data['settings'][s]['editable'] for s in ('radarr','sonarr','general'))
assert all(data['activity']['services'][s]['available'] for s in ('radarr','sonarr'))
for attempt in range(20):
    status = json.loads(urlopen(origin + '/api/services', timeout=2).read())
    if status['version'] == data['profiles']['version']:
        break
    time.sleep(0.1)
assert status['version'] == data['profiles']['version']
assert data['profiles']['configuredServices'] == [] and status['services'] == {}
assert 'do-not-export-this' not in str(status) and 'example.invalid' not in str(status)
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
assert revision() != data['revision']
updated = json.loads(urlopen(origin+'/api/jobs').read())
assert updated['mode']=='off' and revision() == updated['revision']
base = Path(os.environ['ARRPORTER_DATA']) / 'arrporter-transit'
for prefix, name in [('a','JDownloader'), ('b','FTP'), ('c','')]:
    path = base / 'radarr' / '_logs' / (prefix * 64 + '.log')
    path.write_text('Quelle: blackhole; Client-Typ: usenet blackhole\nClient-Name: ' + name + '\n')
assert revision() != updated['revision']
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
from urllib.error import HTTPError
for service in ('radarr','sonarr'):
    job = 'd' * 64
    log = base / service / '_logs' / (job + '.log')
    url = origin + '/api/log/' + service + '/' + job
    try:
        urlopen(url)
    except HTTPError as exc:
        assert exc.code == 404
    else:
        raise AssertionError('No log expected before first write')
    log.write_text('Extras: 3 aktuelle Dateien übernommen.\nAPI_KEY=do-not-export-this\n')
    response = urlopen(url)
    assert response.headers['Cache-Control'] == 'no-store'
    body = response.read()
    assert b'do-not-export-this' not in body
    assert json.loads(body)['lines'][0].startswith('Extras: 3') and json.loads(body)['redacted']
    stamp = json.loads(urlopen(origin+'/api/jobs').read())['revision']
    assert revision() == stamp
    with log.open('a') as out:
        out.write('ERROR: Abbruch in Zeile 123.\n')
    assert revision() != stamp
    assert json.loads(urlopen(url).read())['lines'][-1].endswith('123.')
print('PASS: Radarr and Sonarr logs by ID, redaction, refresh, absent logs')
print('PASS: independent Blackholes, legacy logs, durable source settings, jobs retained')
transit = base / 'radarr' / 'Demo'
state = base / 'radarr' / '_state' / ('e' * 64 + '.json')
state.write_text(json.dumps(dict(status='accepted_unverified', transitFolder='Demo', transitKind='directory',
                                path='/data/arrporter-transit/radarr/Demo', files=[dict(relative='video.mkv', size=999)])))
def inventory():
    response = json.loads(urlopen(origin + '/api/jobs').read())
    row, = [r for r in response['activity']['jobs'] if r['job'] == state.stem]
    return row['status'], row['files'], row['sizeBytes']
assert inventory() == ('absent', None, None)
transit.mkdir()
assert inventory() == ('absent', None, None)
(transit / 'video.mkv').write_bytes(b'video')
assert inventory() == ('transit', 1, 5)
previous = revision()
(transit / 'video.mkv').unlink()
assert revision() != previous
assert inventory() == ('absent', None, None)
assert json.loads(state.read_text())['status'] == 'accepted_unverified'
print('PASS: current transit inventory follows files, leaves job history untouched')
print('PASS: dashboard detects configuration, imports, log-only updates and transit removal')
job = 'f' * 64
log = base / 'radarr' / '_logs' / (job + '.log')
log.write_text(f'START: Modus=false (true=Test), Job={job}\nQuelle: torrent; Client-Typ: qbittorrent\n'
               'Film-Metadaten: {"title":"Im Nebel","year":2024}\nSKIP: Gesperrter Tracker: private.invalid\n')
response = json.loads(urlopen(origin + '/api/jobs').read())
row, = [r for r in response['activity']['jobs'] if r['job'] == job]
assert (row['title'], row['year'], row['status']) == ('Im Nebel', 2024, 'skipped')
assert row['issue'] == 'Quelltracker ausgeschlossen' and 'keine Übergabe' in row['message']
assert 'private.invalid' not in json.dumps(row)
assert not (base / 'radarr' / '_state' / (job + '.json')).exists()
print('PASS: early movie title and tracker exclusion without upload state or private data')
print('PASS: isolated HTTP UI, shared config, recovery modes, filters and packaged scripts')

# Exercise the deployed form API and stable per-instance entry points using only synthetic data.
def dashboard():
    raw = urlopen(origin + '/api/jobs', timeout=10).read()
    assert b'do-not-export-this' not in raw and b'private-demo-key' not in raw
    return json.loads(raw)
def profile(op, identifier, **fields):
    post(action='profile', op=op, id=identifier, version=dashboard()['profiles']['version'], **fields)
profile('save', 'shared', values={'TITLE_LANGUAGE':'de', 'SRRDB_CHECK':False})
for identifier, service in [('radarr-4k','radarr'), ('sonarr-anime','sonarr')]:
    prefix = service.upper()
    profile('add', identifier, name=identifier.title(), enabled=False,
            values={prefix+'_URL':'http://example.invalid:9999', prefix+'_API_KEY':'private-demo-key'},
            **({'copyFrom':service} if service == 'radarr' else {}))
    folder = Path('config/instances') / identifier
    hook = folder / ('radarr-import-chain.sh' if service == 'radarr' else 'sonarr-uppollo.sh')
    assert hook.is_file() and (folder/'settings.conf').stat().st_mode & 0o777 == 0o600
    assert (folder/'filters.conf').read_bytes() == (Path(service) /
            ('filters.conf' if service == 'radarr' else 'filters.conf.example')).read_bytes()
    assert dashboard()['settings'][identifier]['editable']
    logs = base / identifier / '_logs'
    logs.mkdir(parents=True)
    (logs / ('d' * 64 + '.log')).write_text('Extras: 7 aktuelle Dateien übernommen.\n')
    log = json.loads(urlopen(origin + '/api/log/' + identifier + '/' + 'd' * 64).read())
    assert log['lines'][0].startswith('Extras: 7')
jobs = [row for row in dashboard()['activity']['jobs'] if row['job'] == 'd' * 64]
assert {row['instance'] for row in jobs} == {'radarr', 'sonarr', 'radarr-4k', 'sonarr-anime'}
assert len(dashboard()['profiles']['items']) == 4
assert dashboard()['profiles']['shared']['values']['TITLE_LANGUAGE'] == 'de'
assert 'SRRDB_CHECK=false' in Path('arrporter.conf').read_text()
assert list(Path('config/.backups').glob('arrporter.conf.*'))
print('PASS: instance creation, settings, backups, isolated jobs and logs, no credential disclosure')
PY
for hook in config/instances/{radarr-4k/radarr-import-chain,sonarr-anime/sonarr-uppollo}.sh; do
    [[ $("$hook" --version) == "ArrPorter v$version" ]]
    sonarr_eventtype=Test radarr_eventtype=Test "$hook" | grep -q 'deaktiviert'
done
test -L config/live
test -r config/live/scripts/subtitle_check.py
test -r config/live/scripts/nfo_repair.py
test -r config/live/scripts/srrdb_lookup.py
test -r config/live/radarr/radarr_release.py
for hook in sonarr/sonarr-uppollo.sh radarr/radarr-import-chain.sh; do
    [[ $(config/live/"$hook" --version) == "ArrPorter v$version" ]]
done
for app in radarr sonarr; do
    test config/live/"$app"/filters.conf -ef "$app"/filters.conf
    test -x config/live/upload_cleanup/"$app"/cleanup-confirmed.sh
done
test config/live/arrporter.conf -ef arrporter.conf
snapshot=$(readlink config/live)
[[ $snapshot == "versions/$version-"* && $snapshot != "$previous" ]]
diff -qr --no-dereference "$testroot/previous-hooks" "config/$previous"
(cd config/live/scripts && python3 -B -c 'import srrdb_check, srrdb_lookup, subtitle_check, nfo_repair')
(cd config/live/radarr && python3 -B -c 'import radarr_release')
(cd config/live/sonarr && python3 -B -c 'from pack_recovery import link_ignored_nfos; from pack_verify import ignored_nfo_plan')
echo "PASS: upgraded $previous to $snapshot, previous hooks unchanged"
docker compose exec -T ui python3 -IB /app/scripts/publish_hooks.py | grep 'Hooks bereit'
[[ $(readlink config/live) == "$snapshot" ]]
docker compose exec -T ui sh -ec 'test ! -e /app/config/live/scripts/publish_hooks.py && test ! -e /app/config/live/sonarr/recovery_ui.py'
echo "PASS: both hook entrypoints, config, filters and cleanup in $snapshot"

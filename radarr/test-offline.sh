#!/usr/bin/env bash
# Offline integration tests. Requires the same Linux dependencies as the hook.
# All HTTP requests are intercepted by fixtures for curl and urllib.
set -Eeuo pipefail
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
for cmd in python3 bash jq flock realpath sha256sum stat find sort ln mktemp; do
  command -v "$cmd" >/dev/null || { echo "Missing: $cmd"; exit 1; }
done
bash -n "$HERE/radarr-uppollo.sh"
ROOT=$(mktemp -d)
trap 'rm -rf -- "${ROOT:?}"' EXIT
mkdir -p "$ROOT/bin" "$ROOT/media" "$ROOT/upload"
# The xREL and srrDB fixtures are local to these test processes.
cat > "$ROOT/bin/sitecustomize.py" <<'PY'
import io
import json
import os
from urllib.error import HTTPError
import urllib.request
import zlib

class Fixture:
    def open(self, url, timeout):
        url = url.full_url if isinstance(url, urllib.request.Request) else url
        if os.getenv('MOCK_MANUAL'):
            release = os.environ['MOCK_MANUAL']
            stem = 'scene-short_1080p'
            if url == 'https://api.srrdb.com/v1/search/example/scene':
                assert os.environ.get('MOCK_DISCOVER') == 'true'
                return io.BytesIO(json.dumps({'resultsCount': 1, 'results': [{'release': release}]}).encode())
            if url == f'https://www.srrdb.com/download/file/{release}/{stem}.nfo':
                return io.BytesIO(b'original\n')
            assert url == f'https://api.srrdb.com/v1/details/{release}', url
            def file(name, data):
                return dict(name=name, crc=f'{zlib.crc32(data):08X}', size=len(data))
            subs = [file(f'Subs/{stem}_ger{tag}.{ext}', (tag + ext).encode())
                    for tag in ('', '_forced') for ext in ('idx', 'sub')]
            return io.BytesIO(json.dumps({'name': release, 'files': [file(stem+'.nfo', b'original\n'), *subs],
                                          'archived-files': [file(stem+'.mkv', b'video fixture\n')]}).encode())
        if url.startswith(('https://api.xrel.to/v2/', 'https://api-alternate.xrel.top/v2/')):
            assert os.getenv('MOCK_XREL_CANONICAL'), url
            if os.getenv('MOCK_XREL_REQUESTS'):
                with open(os.environ['MOCK_XREL_REQUESTS'], 'a') as calls:
                    print(url, file=calls)
                if url.startswith('https://api.xrel.to/') or os.getenv('MOCK_XREL_BOTH_FORBIDDEN'):
                    raise HTTPError(url, 403, 'Forbidden', {}, io.BytesIO())
            return io.BytesIO(json.dumps({'dirname': os.environ['MOCK_XREL_CANONICAL']}).encode())
        if os.getenv('MOCK_XREL_VIDEO'):
            assert url.startswith('https://api.srrdb.com/v1/details/'), url
            result = {'name': os.environ['radarr_moviefile_scenename'], 'files': [],
                      'archived-files': [{'name': os.environ['MOCK_XREL_VIDEO'],
                                          'crc': '%08X' % zlib.crc32(b'video fixture\n')}]}
            if os.getenv('MOCK_XREL_NFO'):
                result['files'].append({'name': os.environ['MOCK_XREL_NFO'],
                                        'crc': '%08X' % zlib.crc32(b'matching NFO\n')})
            return io.BytesIO(json.dumps(result).encode())
        if os.getenv('MOCK_SRRDB_NFO'):
            release = os.environ['radarr_moviefile_scenename']
            original = b'original\n'
            if url == f'https://www.srrdb.com/download/file/{release}/release.nfo':
                return io.BytesIO(b'invalid' if os.getenv('MOCK_BAD_NFO') else original)
            assert url == f'https://api.srrdb.com/v1/details/{release}', url
            result = {'name': release, 'files': [{'name': 'release.nfo', 'crc': '%08X' % zlib.crc32(original)}],
                      'archived-files': [{'name': 'Original.Download.Name.mkv', 'crc': '%08X' % zlib.crc32(b'video fixture\n')}]}
            return io.BytesIO(json.dumps(result).encode())
        assert url.startswith('https://api.srrdb.com/v1/details/'), url
        if os.getenv('MOCK_SRRDB_MISSING') or os.getenv('MOCK_SRRDB_CORRUPT'):
            release = url.rsplit('/', 1)[1]
            crc = zlib.crc32(b'video fixture\n')
            rows = [{'name': 'Original.Download.Name.mkv', 'size': 14, 'crc': f'{crc:08X}'}]
            if os.getenv('MOCK_SRRDB_MISSING'):
                rows.append({'name': 'Subs/forced.idx', 'size': 12, 'crc': '12345678'})
            else:
                rows[0]['crc'] = '00000000'
            result = {'name': release, 'files': [], 'archived-files': rows}
        else:
            result = []
        return io.BytesIO(json.dumps(result).encode())

urllib.request.build_opener = lambda *handlers: Fixture()
PY
export PYTHONPATH="$ROOT/bin"
cat > "$ROOT/filters.conf" <<'FILTERS'
EXCLUDED_INDEXERS=('blocked-indexer')
EXCLUDED_GROUPS=()
NFO_REQUIRED_GROUPS=()
declare -A ALLOWED_TAGS=([TESTBLOCK]=false)
declare -A ALLOWED_RESOLUTIONS=([1080p]=true [2160p]=false)
FILTERS
export RADARR_EXTRAS_MANIFEST="$ROOT/extras.json"
jq -n --arg dest "$ROOT/media" '{destination:$dest,files:[]}' > "$RADARR_EXTRAS_MANIFEST"
printf 'video fixture\n' > "$ROOT/media/video.mkv"
cat > "$ROOT/bin/curl" <<'MOCK'
#!/usr/bin/env bash
set -eu
out='' cookie='' payload='' url=''
while (($#)); do
 case "$1" in
 --output) out=$2; shift 2;;
 --cookie-jar) cookie=$2; shift 2;;
 --data-binary) payload=${2#@}; shift 2;;
 *) url=$1; shift;;
 esac
done
case "$url" in
 */auth/login) printf '%s' "${MOCK_LOGIN:-Ok.}" > "$out"; touch "$cookie";;
 */torrents/trackers) printf '[{"url":"https://%s/announce"}]' "${MOCK_TRACKER:-allowed.invalid}" > "$out";;
 */api/upload)
   cp "$payload" "$MOCK_CAPTURE"
   printf 'called\n' >> "$MOCK_CALLS"
   printf '{}' > "$out"
   [[ ${MOCK_TIMEOUT:-false} != true ]] || exit 28
   printf '%s' "${MOCK_STATUS:-200}";;
 *) echo "Unexpected HTTP request: $url" >&2; exit 99;;
esac
MOCK
chmod +x "$ROOT/bin/curl"
export PATH="$ROOT/bin:$PATH"
export radarr_eventtype=Download radarr_download_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
export radarr_download_client_type=QBittorrent
export radarr_movie_path="$ROOT/media" radarr_moviefile_path="$ROOT/media/video.mkv"
export radarr_moviefile_sourcepath='/downloads/Original Folder (2026)/Original.Download.Name.mkv'
export radarr_moviefile_sourcefolder='/downloads/Original Folder (2026)/'
FOLDER='Original Folder (2026)'
export radarr_moviefile_quality='Bluray-1080p' radarr_moviefile_scenename='Example.2026.1080p.BluRay-ExampleGroup'
export radarr_movie_imdbid=tt1234567 radarr_movie_tmdbid=123
export MOCK_CAPTURE="$ROOT/payload.json" MOCK_CALLS="$ROOT/calls"
export UPPOLLO_CONFIG="$ROOT/test.conf"
setup_case() {
  CASE=$1
  unset MOCK_STATUS MOCK_TIMEOUT MOCK_TRACKER MOCK_LOGIN
  cat > "$UPPOLLO_CONFIG" <<EOF
UPPOLLO_URL='http://mock.invalid/api/upload'
API_KEY='test-only'
QBIT_URL='http://mock.invalid'
QBIT_USER='test'
QBIT_PASS='test'
TRANSIT_BASE='$ROOT/transit-$CASE'
FILTER_CONFIG='$ROOT/filters.conf'
CLIENT_UPLOAD_BASE='$ROOT/upload'
SPECIAL_GROUP='ExampleGroup'
CLIENT_SPECIAL_BASE='$ROOT/upload'
DRY_RUN=false
XREL_CHECK=false
EOF
}
run() { bash "$HERE/radarr-uppollo.sh" "$@"; }
assert_state() {
  local files=("$ROOT/transit-$CASE/_state/"*.json)
  jq -e --arg expected "$1" '.status == $expected' "${files[0]}" >/dev/null
}
setup_case dry
run --dry-run
[[ ! -e "$MOCK_CALLS" && ! -d "$ROOT/transit-dry/$FOLDER" ]]
echo 'PASS: dry run without POST or transit release folder'
(
  export radarr_download_client_type='Usenet Blackhole' radarr_download_client
  setup_case client_names
  for radarr_download_client in 'FTP 1.2' 'OCH [B] & Büro #2'; do
    run --dry-run
    grep -Fq "Client-Name: $radarr_download_client" "$ROOT/transit-$CASE/_logs/"*.log
  done
  grep -Fq 'Quelle: blackhole; Client-Typ: usenet blackhole' "$ROOT/transit-$CASE/_logs/"*.log
  setup_case private_client
  for radarr_download_client in 'https://private.invalid' 'API_Key private' $'Injected\nClient-Name: private' '/private/download'; do
    run --dry-run
  done
  if grep -Eq 'Client-Name: |Injected|private\.invalid|API_Key|/private/download' "$ROOT/transit-$CASE/_logs/"*.log; then
    echo 'FAIL: unsafe client label logged'; exit 1
  fi
  [[ ! -e "$MOCK_CALLS" ]]
  echo 'PASS: named Blackholes distinguished, sensitive and multiline client labels omitted'
)
setup_case srrdb-missing
if MOCK_SRRDB_MISSING=true run; then exit 1; fi
grep -Fq 'fehlt: Subs/forced.idx' "$ROOT/transit-srrdb-missing/_logs/"*.log
[[ ! -e "$MOCK_CALLS" && ! -d "$ROOT/transit-srrdb-missing/$FOLDER" ]]
echo 'PASS: srrDB names missing subtitle and stops before staging or POST'
setup_case srrdb-crc
if MOCK_SRRDB_CORRUPT=true run; then exit 1; fi
grep -Fq 'CRC32 weicht ab: Original.Download.Name.mkv' "$ROOT/transit-srrdb-crc/_logs/"*.log
[[ ! -e "$MOCK_CALLS" && ! -d "$ROOT/transit-srrdb-crc/$FOLDER" ]]
echo 'PASS: mismatched CRC32 stops before staging or POST'
(
  export radarr_moviefile_scenename='Example.2026.1080p-WEEBPINN'
  export radarr_moviefile_sourcepath='/downloads/Original Folder (2026)/example.2026.1080p-weebpinn.mkv'
  export MOCK_XREL_CANONICAL='Example.2026.1080p-WeebPinn'
  export MOCK_XREL_VIDEO='Example.2026.1080p-WeebPinn.mkv'
  setup_case xrel-dry
  printf 'XREL_CHECK=true\n' >> "$UPPOLLO_CONFIG"
  run --dry-run
  [[ ! -e "$MOCK_CALLS" && ! -e "$ROOT/transit-xrel-dry/$MOCK_XREL_VIDEO" ]]
  grep -Fq 'srrDB OK:' "$ROOT/transit-xrel-dry/_logs/"*.log
  grep -Fq "Pfad=$ROOT/transit-xrel-dry/$MOCK_XREL_VIDEO" "$ROOT/transit-xrel-dry/_logs/"*.log
  echo 'PASS: dry run checks corrected xREL spelling with srrDB before staging or POST'
  (
    printf 'https://%s/v2/p2p/rls_info.json?dirname=%s\n' \
      api.xrel.to "$radarr_moviefile_scenename" api-alternate.xrel.top "$radarr_moviefile_scenename" \
      > "$ROOT/expected-xrel-requests"
    setup_case xrel-fallback
    printf 'XREL_CHECK=true\n' >> "$UPPOLLO_CONFIG"
    MOCK_XREL_REQUESTS="$ROOT/$CASE.requests" run --dry-run
    cmp "$ROOT/expected-xrel-requests" "$ROOT/$CASE.requests"
    grep -Fq 'srrDB OK:' "$ROOT/transit-$CASE/_logs/"*.log
    grep -Fq "Pfad=$ROOT/transit-$CASE/$MOCK_XREL_VIDEO" "$ROOT/transit-$CASE/_logs/"*.log
    [[ ! -e "$MOCK_CALLS" && ! -e "$ROOT/transit-$CASE/$MOCK_XREL_VIDEO" ]]
    echo 'PASS: xREL 403 retries the same lookup on the alternate API and validates the corrected name in dry run'
    setup_case xrel-both-forbidden
    printf 'XREL_CHECK=true\n' >> "$UPPOLLO_CONFIG"
    if MOCK_XREL_REQUESTS="$ROOT/$CASE.requests" MOCK_XREL_BOTH_FORBIDDEN=true run; then exit 1; fi
    cmp "$ROOT/expected-xrel-requests" "$ROOT/$CASE.requests"
    grep -Fq 'HTTP 403' "$ROOT/transit-$CASE/_logs/"*.log
    [[ ! -e "$MOCK_CALLS" && ! -e "$ROOT/transit-$CASE/$MOCK_XREL_VIDEO" ]]
    echo 'PASS: two xREL 403 responses stop a live hook before staging or POST'
  )
  setup_case xrel-mismatch
  printf 'XREL_CHECK=true\n' >> "$UPPOLLO_CONFIG"
  if MOCK_XREL_CANONICAL='Different.2026.1080p-WeebPinn' run; then exit 1; fi
  grep -Fq 'xREL: Release-Name weicht ab:' "$ROOT/transit-xrel-mismatch/_logs/"*.log
  [[ ! -e "$MOCK_CALLS" && ! -e "$ROOT/transit-xrel-mismatch/$MOCK_XREL_VIDEO" ]]
  echo 'PASS: different xREL release stops before staging or POST'
  (
    # The release directory uses mixed case, but the original MKV is lowercase.
    export radarr_moviefile_scenename='Example.Movie.2020.German.DL.1080p.WEB.x264-Group'
    export MOCK_XREL_CANONICAL="$radarr_moviefile_scenename"
    export MOCK_XREL_VIDEO="${radarr_moviefile_scenename,,}.mkv"
    export radarr_moviefile_sourcefolder="$ROOT/download/$radarr_moviefile_scenename"
    export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/$MOCK_XREL_VIDEO"
    mkdir -p "$radarr_moviefile_sourcefolder"
    printf 'matching NFO\n' > "$radarr_moviefile_sourcefolder/scene.nfo"
    export MOCK_XREL_NFO='scene.nfo'
    setup_case srrdb-mkv-case
    printf 'XREL_CHECK=true\n' >> "$UPPOLLO_CONFIG"
    MOCK_XREL_REQUESTS="$ROOT/$CASE.requests" bash "$HERE/radarr-import-chain.sh"
    dest="$ROOT/transit-$CASE/$radarr_moviefile_scenename"
    grep -Fq 'HTTP 403' "$ROOT/transit-$CASE/_logs/"*.log
    grep -Fq 'Vorrang vor xREL' "$ROOT/transit-$CASE/_logs/"*.log
    grep -Fq 'srrDB OK:' "$ROOT/transit-$CASE/_logs/"*.log
    [[ "$dest/$MOCK_XREL_VIDEO" -ef "$radarr_moviefile_path" && ! -e "$dest/$MOCK_XREL_CANONICAL.mkv" ]]
    cmp "$dest/scene.nfo" "$radarr_moviefile_sourcefolder/scene.nfo"
    jq -e --arg path "$dest" '.Path == $path' "$MOCK_CAPTURE" >/dev/null
    jq -e --arg path "$dest" --arg name "$MOCK_XREL_VIDEO" \
      '.path == $path and .transitVideoName == $name and .files[0].relative == $name' "$ROOT/transit-$CASE/_state/"*.json >/dev/null
    [[ $(wc -l < "$MOCK_CALLS") == 1 ]]
    rm -f -- "$MOCK_CALLS" "$MOCK_CAPTURE"
    echo 'PASS: srrDB overrides xREL only for the MKV, preserving the release directory and NFO'
  )
  setup_case xrel-direct
  printf 'XREL_CHECK=true\n' >> "$UPPOLLO_CONFIG"
  run
  [[ "$radarr_moviefile_path" -ef "$ROOT/transit-xrel-direct/$MOCK_XREL_VIDEO" ]]
  jq -e --arg path "$ROOT/transit-xrel-direct/$MOCK_XREL_VIDEO" '.Path == $path' "$MOCK_CAPTURE" >/dev/null
  jq -e --arg path "$ROOT/transit-xrel-direct/$MOCK_XREL_VIDEO" --arg name "$MOCK_XREL_VIDEO" \
    '.path == $path and .transitVideoName == $name and .files[0].relative == $name' "$ROOT/transit-xrel-direct/_state/"*.json >/dev/null
  [[ $(cat "$radarr_moviefile_path") == 'video fixture' && ! -e "$ROOT/media/$MOCK_XREL_VIDEO" ]]
  rm -f -- "$MOCK_CALLS" "$MOCK_CAPTURE"
  echo 'PASS: xREL direct-file plan, POST and hardlink agree; library filename and bytes preserved'
  setup_case xrel-invalid-setting
  printf 'XREL_CHECK=yes\n' >> "$UPPOLLO_CONFIG"
  if radarr_eventtype=Test run; then exit 1; fi
  [[ ! -e "$MOCK_CALLS" ]]
  echo 'PASS: Test event rejects invalid XREL_CHECK before any release lookup'
)
setup_case accepted
run
assert_state accepted_unverified
jq -e '.Category == "ExampleGroup" and .TMDBID == 123' "$MOCK_CAPTURE" >/dev/null
[[ "$radarr_moviefile_path" -ef "$ROOT/transit-accepted/$FOLDER/Original.Download.Name.mkv" ]]
[[ ! -e "$ROOT/transit-accepted/$FOLDER/video.mkv" ]]
run
[[ $(wc -l < "$MOCK_CALLS") == 1 ]]
echo 'PASS: accepted, hardlink, category, duplicate prevention, retained transit'
setup_case timeout
export MOCK_TIMEOUT=true
if run; then echo 'FAIL: timeout accepted'; exit 1; fi
assert_state outcome_unknown
echo 'PASS: timeout remains ambiguous and keeps files'
setup_case http_error
export MOCK_STATUS=500
if run; then echo 'FAIL: HTTP error accepted'; exit 1; fi
assert_state http_error
echo 'PASS: HTTP error'
setup_case blocked
export MOCK_TRACKER=blocked-indexer.invalid
calls_before=$(wc -l < "$MOCK_CALLS")
(
  export radarr_movie_title='Café: Wer ist „Léo“?' radarr_movie_year=2026 radarr_download_client='qBittorrent'
  run
)
[[ ! -d "$ROOT/transit-blocked/$FOLDER" ]]
[[ $(wc -l < "$MOCK_CALLS") == "$calls_before" ]]
grep -Fq 'SKIP: Gesperrter Tracker: blocked-indexer' "$ROOT/transit-$CASE/_logs/"*.log
grep -Fq 'Client-Name: qBittorrent' "$ROOT/transit-$CASE/_logs/"*.log
sed -n 's/^.* Film-Metadaten: //p' "$ROOT/transit-$CASE/_logs/"*.log |
  jq -se --arg release "$radarr_moviefile_scenename" '. == [{title:"Café: Wer ist „Léo“?",year:2026,release:$release}]' >/dev/null
echo 'PASS: blocked tracker retains movie metadata without staging or POST'
(
  setup_case unsafe_movie
  export MOCK_TRACKER=blocked-indexer.invalid
  export radarr_movie_title=$'private\nERROR: injected' radarr_movie_year='unknown'
  export radarr_moviefile_scenename='https://private.invalid/access' radarr_release_title='API_KEY: private'
  unset radarr_download_client_release_title
  run
  grep -Fq 'SKIP: Gesperrter Tracker' "$ROOT/transit-$CASE/_logs/"*.log
  if grep -Eq 'Film-Metadaten|private|injected|API_KEY' "$ROOT/transit-$CASE/_logs/"*.log; then
    echo 'FAIL: unsafe movie metadata logged'; exit 1
  fi
  echo 'PASS: unsafe display metadata omitted without changing filter results'
)
setup_case login
export MOCK_LOGIN=Fails.
if run; then echo 'FAIL: bad login accepted'; exit 1; fi
echo 'PASS: bad login'
setup_case unsafe
export radarr_moviefile_scenename='../Example.1080p-ExampleGroup'
if run; then echo 'FAIL: unsafe name accepted'; exit 1; fi
echo 'PASS: unsafe release name'
setup_case resolution
export radarr_moviefile_scenename='Example.2160p-ExampleGroup'
run
[[ ! -d "$ROOT/transit-resolution/$FOLDER" ]]
echo 'PASS: forbidden resolution'
setup_case usenet
export radarr_download_client_type=Sabnzbd radarr_download_id=SABnzbd_nzo_example
export radarr_release_indexer='ExampleIndexer (Prowlarr)'
export radarr_moviefile_scenename='Example.2026.1080p.BluRay-ExampleGroup'
# Any accidental qBittorrent login must fail this case.
export MOCK_LOGIN=Fails.
run --dry-run
grep -q 'DRY RUN OK' "$ROOT/transit-usenet/_logs/"*.log
echo 'PASS: SABnzbd ID accepted without qBittorrent login'
setup_case usenet_blocked
export radarr_release_indexer='blocked-indexer'
run
[[ ! -d "$ROOT/transit-usenet_blocked/$FOLDER" ]]
grep -q 'Gesperrter Usenet-Indexer' "$ROOT/transit-usenet_blocked/_logs/"*.log
echo 'PASS: Usenet indexer blacklist'
setup_case unknown_client
export radarr_download_client_type=Unknown
if run; then echo 'FAIL: unknown client accepted'; exit 1; fi
echo 'PASS: unknown client is not mistaken for Usenet'
setup_case direct_group
export radarr_download_client_type=Sabnzbd radarr_release_indexer=ExampleIndexer
export radarr_moviefile_scenename='Example.2026.1080p-sNk'
run
assert_state accepted_unverified
[[ "$radarr_moviefile_path" -ef "$ROOT/transit-direct_group/Original.Download.Name.mkv" ]]
jq -e --arg path "$ROOT/transit-direct_group/Original.Download.Name.mkv" '.Path == $path' "$MOCK_CAPTURE" >/dev/null
echo 'PASS: erlaubte Gruppe ohne Beachtung der Schreibweise direkt übergeben'
setup_case target_exists
mkdir "$ROOT/upload/$FOLDER"
export radarr_moviefile_scenename='Example.2026.1080p-OTHER'
if run; then echo 'FAIL: vorhandenes Ziel akzeptiert'; exit 1; fi
[[ ! -e "$ROOT/transit-target_exists/$FOLDER" ]]
rmdir "$ROOT/upload/$FOLDER"
echo 'PASS: vorhandenes Upload-Ziel stoppt vor der Vorbereitung'
setup_case missing_original
export radarr_download_client_type=Sabnzbd radarr_release_indexer=ExampleIndexer
unset radarr_moviefile_sourcepath
if run; then echo 'FAIL: missing original name accepted'; exit 1; fi
echo 'PASS: missing original filename stops the upload'
setup_case missing_folder
export radarr_moviefile_sourcepath='/downloads/Original.Download.Name.mkv'
unset radarr_moviefile_sourcefolder
if run; then echo 'FAIL: missing source folder accepted'; exit 1; fi
echo 'PASS: missing original folder stops the upload'
mkdir -p "$ROOT/download/$FOLDER"
export radarr_release_title="$FOLDER"
export radarr_moviefile_sourcefolder="$ROOT/download/$FOLDER"
export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/Original.Download.Name.mkv"
printf 'library sidecar\n' > "$ROOT/media/video.nfo"
printf 'old\n' > "$ROOT/media/release.nfo"
setup_case chain_srrdb_failure
if MOCK_SRRDB_MISSING=true bash "$HERE/radarr-import-chain.sh"; then exit 1; fi
[[ $(cat "$ROOT/media/video.nfo") == 'library sidecar' && -f "$ROOT/media/release.nfo" ]]
printf 'new\n' > "$radarr_moviefile_sourcefolder/release.nfo"
setup_case chain_dry
sed -i 's/^DRY_RUN=false$/DRY_RUN=true/' "$UPPOLLO_CONFIG"
bash "$HERE/radarr-import-chain.sh"
grep -q 'DRY RUN OK' "$ROOT/transit-chain_dry/_logs/"*.log
[[ $(cat "$ROOT/media/release.nfo") == old && -f "$ROOT/media/video.nfo" ]]
setup_case chain_live
bash "$HERE/radarr-import-chain.sh"
cmp "$radarr_moviefile_sourcefolder/release.nfo" "$ROOT/media/release.nfo"
cmp "$ROOT/media/release.nfo" "$ROOT/transit-chain_live/$FOLDER/release.nfo"
[[ ! -e "$ROOT/media/video.nfo" ]]
setup_case chain_no_nfo
rm -- "$radarr_moviefile_sourcefolder/release.nfo"
printf 'library sidecar\n' > "$ROOT/media/video.nfo"
bash "$HERE/radarr-import-chain.sh"
[[ -f "$ROOT/media/video.nfo" && ! -e "$ROOT/transit-chain_no_nfo/$FOLDER/video.nfo" ]]
echo 'PASS: library NFO protected on srrDB failure, dry run and ambiguous empty source; live upgrade uses original'
export radarr_moviefile_sourcefolder="$ROOT/download/$radarr_moviefile_scenename"
export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/Original.Download.Name.mkv"
mkdir -p "$radarr_moviefile_sourcefolder"
printf 'original\r\n' > "$radarr_moviefile_sourcefolder/release.nfo"
printf 'original\n' > "$ROOT/expected.nfo"
setup_case repaired_dry
sed -i 's/^DRY_RUN=false$/DRY_RUN=true/' "$UPPOLLO_CONFIG"
MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
grep -Fq 'Original-NFO geladen und geprüft' "$ROOT/transit-repaired_dry/_logs/"*.log
[[ ! -e "$ROOT/media/release.nfo" && ! -e "$ROOT/transit-repaired_dry/$radarr_moviefile_scenename" ]]
cmp <(printf 'original\r\n') "$radarr_moviefile_sourcefolder/release.nfo"
setup_case bad_nfo
if MOCK_SRRDB_NFO=true MOCK_BAD_NFO=true bash "$HERE/radarr-import-chain.sh"; then exit 1; fi
grep -Fq 'CRC32 der geladenen NFO weicht ab' "$ROOT/transit-bad_nfo/_logs/"*.log
cmp <(printf 'original\r\n') "$radarr_moviefile_sourcefolder/release.nfo"
[[ ! -e "$ROOT/media/release.nfo" && ! -e "$ROOT/transit-bad_nfo/$radarr_moviefile_scenename" ]]
setup_case repaired_live
MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
cmp "$ROOT/expected.nfo" "$ROOT/media/release.nfo"
cmp "$ROOT/expected.nfo" "$ROOT/transit-repaired_live/$radarr_moviefile_scenename/release.nfo"
[[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-repaired_live/$radarr_moviefile_scenename/release.nfo" ]]
[[ ! "$ROOT/media/release.nfo" -ef "$radarr_moviefile_sourcefolder/release.nfo" ]]
cmp "$ROOT/expected.nfo" "$radarr_moviefile_sourcefolder/release.nfo"
grep -Fq 'Download-NFO durch geprüftes Original ersetzt' "$ROOT/transit-repaired_live/_logs/"*.log
echo 'PASS: SABnzbd source repaired separately from library and transit only after live CRC verification'
(
  export radarr_download_client_type='Usenet Blackhole'
  setup_case repaired_blackhole
  printf 'original\r\n' > "$radarr_moviefile_sourcefolder/release.nfo"
  MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
  cmp "$ROOT/expected.nfo" "$radarr_moviefile_sourcefolder/release.nfo"
  [[ ! "$ROOT/media/release.nfo" -ef "$radarr_moviefile_sourcefolder/release.nfo" ]]
  export radarr_download_client_type=QBittorrent radarr_download_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  setup_case repaired_torrent
  printf 'original\r\n' > "$radarr_moviefile_sourcefolder/release.nfo"
  ln "$radarr_moviefile_sourcefolder/release.nfo" "$ROOT/torrent-original.nfo"
  MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
  cmp <(printf 'original\r\n') "$radarr_moviefile_sourcefolder/release.nfo"
  [[ "$ROOT/torrent-original.nfo" -ef "$radarr_moviefile_sourcefolder/release.nfo" ]]
  cmp "$ROOT/expected.nfo" "$ROOT/media/release.nfo"
  [[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-repaired_torrent/$radarr_moviefile_scenename/release.nfo" ]]
  echo 'PASS: Blackhole source repaired, qBittorrent source untouched'
)
export radarr_moviefile_scenename='Movie.1080p-snk'
export radarr_moviefile_sourcefolder="$ROOT/download/$radarr_moviefile_scenename"
export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/Original.Download.Name.mkv"
mkdir -p "$radarr_moviefile_sourcefolder"
printf '\nNFO_REQUIRED_GROUPS=(snk)\n' >> "$ROOT/filters.conf"
setup_case required_missing
bash "$HERE/radarr-import-chain.sh"
grep -Fq 'Keine brauchbare NFO für snk' "$ROOT/transit-required_missing/_logs/"*.log
setup_case required_srrdb_off
echo 'SRRDB_CHECK=false' >> "$UPPOLLO_CONFIG"
MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
grep -Fq 'srrDB: Abgleich deaktiviert.' "$ROOT/transit-required_srrdb_off/_logs/"*.log
grep -Fq 'Keine brauchbare NFO für snk' "$ROOT/transit-required_srrdb_off/_logs/"*.log
[[ ! -e "$ROOT/transit-required_srrdb_off/$radarr_moviefile_scenename" ]]
echo 'PASS: deaktivierter srrDB-Abgleich belässt die lokale NFO-Pflicht'
setup_case required_restored
MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
cmp "$ROOT/expected.nfo" "$ROOT/transit-required_restored/$radarr_moviefile_scenename/release.nfo"
[[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-required_restored/$radarr_moviefile_scenename/release.nfo" ]]
cmp "$ROOT/expected.nfo" "$ROOT/media/release.nfo"
[[ -f "$ROOT/transit-required_restored/$radarr_moviefile_scenename/Original.Download.Name.mkv" ]]
[[ ! -e "$radarr_moviefile_sourcefolder/release.nfo" ]]
echo 'PASS: required NFO restored into directory layout for direct-MKV group'
(
  setup_case required_duplicate
  before=$(wc -l < "$MOCK_CALLS")
  printf 'original\r\n' > "$radarr_moviefile_sourcefolder/release.nfo"
  cp "$radarr_moviefile_sourcefolder/release.nfo" "$radarr_moviefile_sourcefolder/release(1).nfo"
  MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
  assert_state accepted_unverified
  cmp "$ROOT/expected.nfo" "$radarr_moviefile_sourcefolder/release.nfo"
  cmp "$ROOT/expected.nfo" "$ROOT/media/release.nfo"
  [[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-$CASE/$radarr_moviefile_scenename/release.nfo" ]]
  [[ ! -e "$radarr_moviefile_sourcefolder/release(1).nfo" && ! -e "$ROOT/media/release(1).nfo" ]]
  [[ ! -e "$ROOT/transit-$CASE/$radarr_moviefile_scenename/release(1).nfo" ]]
  [[ $(wc -l < "$MOCK_CALLS") -eq $((before + 1)) ]]
  setup_case required_duplicate_local
  cp "$radarr_moviefile_sourcefolder/release.nfo" "$radarr_moviefile_sourcefolder/release(1).nfo"
  # A redundant NFO fetch would return corrupt bytes and fail this import.
  MOCK_SRRDB_NFO=true MOCK_BAD_NFO=true bash "$HERE/radarr-import-chain.sh"
  assert_state accepted_unverified
  grep -Fq 'kein Download erforderlich' "$ROOT/transit-$CASE/_logs/"*.log
  [[ ! -e "$radarr_moviefile_sourcefolder/release(1).nfo" ]]
  [[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-$CASE/$radarr_moviefile_scenename/release.nfo" ]]
  [[ $(wc -l < "$MOCK_CALLS") -eq $((before + 2)) ]]
  setup_case required_crc_match
  # A release-name match with the wrong IMDb ID must not mask a valid NFO.
  printf 'IMDb tt9876543\n' > "$radarr_moviefile_sourcefolder/$radarr_moviefile_scenename.nfo"
  MOCK_SRRDB_NFO=true MOCK_BAD_NFO=true bash "$HERE/radarr-import-chain.sh"
  assert_state accepted_unverified
  grep -Fq 'kein Download erforderlich' "$ROOT/transit-$CASE/_logs/"*.log
  cmp "$ROOT/expected.nfo" "$radarr_moviefile_sourcefolder/release.nfo"
  [[ ! -e "$radarr_moviefile_sourcefolder/$radarr_moviefile_scenename.nfo" ]]
  [[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-$CASE/$radarr_moviefile_scenename/release.nfo" ]]
  [[ $(wc -l < "$MOCK_CALLS") -eq $((before + 3)) ]]
  setup_case required_crc_miss
  printf 'first\n' > "$radarr_moviefile_sourcefolder/release.nfo"
  printf 'second\n' > "$radarr_moviefile_sourcefolder/release(1).nfo"
  MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
  assert_state accepted_unverified
  grep -Fq 'Original-NFO geladen und geprüft' "$ROOT/transit-$CASE/_logs/"*.log
  cmp "$ROOT/expected.nfo" "$radarr_moviefile_sourcefolder/release.nfo"
  [[ ! -e "$radarr_moviefile_sourcefolder/release(1).nfo" ]]
  [[ "$ROOT/media/release.nfo" -ef "$ROOT/transit-$CASE/$radarr_moviefile_scenename/release.nfo" ]]
  [[ $(wc -l < "$MOCK_CALLS") -eq $((before + 4)) ]]
  echo 'PASS: NFO-Pflicht prüft die CRC32 aller Kandidaten und lädt nur bei Bedarf das Original'
)
(
  export radarr_download_client_type='Usenet Blackhole'
  unset radarr_moviefile_scenename radarr_release_title radarr_download_client_release_title
  export radarr_moviefile_sourcefolder="$ROOT/complete/movies"
  release='Loose.Film.2026.1080p-GROUP'
  export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/$release.mkv"
  mkdir -p "$radarr_moviefile_sourcefolder/Other.Movie/Subs"
  printf 'wrong film\n' > "$radarr_moviefile_sourcefolder/Other.Movie/foreign.nfo"
  printf 'wrong sub\n' > "$radarr_moviefile_sourcefolder/Other.Movie/Subs/de.srt"
  printf 'existing\n' > "$ROOT/media/existing.nfo"
  setup_case loose_blackhole
  bash "$HERE/radarr-import-chain.sh"
  grep -Fq "Release-Name: $release" "$ROOT/transit-$CASE/_logs/"*.log
  grep -Fq 'Extras: Einzeldatei' "$ROOT/transit-$CASE/_logs/"*.log
  [[ ! -e "$ROOT/media/Other.Movie" && $(cat "$ROOT/media/existing.nfo") == existing ]]
  [[ ! -e "$ROOT/transit-$CASE/movies" && ! -e "$ROOT/transit-$CASE/$release" ]]
  [[ "$ROOT/transit-$CASE/$release.mkv" -ef "$radarr_moviefile_path" ]]
  jq -e --arg path "$ROOT/transit-$CASE/$release.mkv" '.Path == $path' "$MOCK_CAPTURE" >/dev/null
  jq -e --arg release "$release" '.release == $release and .transitKind == "file" and .transitFolder == $release and (.files | length) == 1' \
    "$ROOT/transit-$CASE/_state/"*.json >/dev/null
  echo 'PASS: loose Blackhole video goes directly to transit, ignores sibling downloads and preserves existing library NFO'

  setup_case loose_local_extras
  printf 'matching\n' > "$radarr_moviefile_sourcefolder/$release.nfo"
  bash "$HERE/radarr-import-chain.sh"
  cmp "$radarr_moviefile_sourcefolder/$release.nfo" "$ROOT/transit-$CASE/$release/$release.nfo"
  [[ "$ROOT/transit-$CASE/$release/$release.mkv" -ef "$radarr_moviefile_path" ]]
  echo 'PASS: matching local NFO keeps a release folder even without an srrDB entry'

  setup_case loose_filtered
  printf 'unrelated\n' > "$radarr_moviefile_sourcefolder/another.nfo"
  export radarr_moviefile_scenename='Loose.Film.TESTBLOCK.1080p-GROUP'
  export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/$radarr_moviefile_scenename.mkv"
  bash "$HERE/radarr-import-chain.sh"
  grep -Fq 'Gesperrter Tag: TESTBLOCK' "$ROOT/transit-$CASE/_logs/"*.log
  [[ ! -e "$ROOT/media/Other.Movie" && ! -e "$ROOT/media/another.nfo" && $(cat "$ROOT/media/$release.nfo") == matching ]]
  echo 'PASS: filtered loose import does not commit foreign extras or prune existing NFOs'

  setup_case loose_repaired
  export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/Original.Download.Name.mkv"
  export radarr_moviefile_scenename='Restored.1080p-snk'
  MOCK_SRRDB_NFO=true bash "$HERE/radarr-import-chain.sh"
  cmp "$ROOT/expected.nfo" "$ROOT/media/release.nfo"
  cmp "$ROOT/expected.nfo" "$ROOT/transit-$CASE/$radarr_moviefile_scenename/release.nfo"
  [[ ! -e "$ROOT/media/Other.Movie" && ! -e "$ROOT/media/another.nfo" ]]
  [[ $(cat "$radarr_moviefile_sourcefolder/Other.Movie/foreign.nfo") == 'wrong film' ]]
  echo 'PASS: verified srrDB replacement reaches library and transit for a loose file'
)
(
  export radarr_download_client_type='Usenet Blackhole' radarr_movie_title='Example Saga 3: Ending'
  export radarr_movie_year=2014 radarr_moviefile_releasegroup=SCENE
  export MOCK_MANUAL='Example.Saga.Ends.2014.German.1080p.BluRay.x264-SCENE'
  export radarr_movie_path="$ROOT/manual-media" radarr_moviefile_path="$ROOT/manual-media/Renamed.mkv"
  mkdir "$radarr_movie_path"
  printf 'video fixture\n' > "$radarr_moviefile_path"
  unset radarr_moviefile_scenename radarr_release_title radarr_download_client_release_title
  for mode in folder search; do
    setup_case manual_"$mode"
    if [[ $mode == folder ]]; then
      export radarr_moviefile_sourcefolder="$ROOT/manual/$MOCK_MANUAL"
      unset MOCK_DISCOVER
    else
      export radarr_moviefile_sourcefolder="$ROOT/manual/movies"
      export MOCK_DISCOVER=true
    fi
    mkdir -p "$radarr_moviefile_sourcefolder"
    stem=scene-short_1080p
    export radarr_moviefile_sourcepath="$radarr_moviefile_sourcefolder/$stem.mkv"
    printf 'changed\n' > "$radarr_moviefile_sourcefolder/$stem.nfo"
    for tag in '' _forced; do
      for ext in idx sub; do
        printf '%s%s' "$tag" "$ext" > "$radarr_moviefile_sourcefolder/${stem}_ger$tag.$ext"
      done
    done
    dest="$ROOT/transit-$CASE/$MOCK_MANUAL"
    before=$(wc -l < "$MOCK_CALLS")
    bash "$HERE/radarr-import-chain.sh"
    [[ $(wc -l < "$MOCK_CALLS") == "$((before+1))" ]]
    jq -e --arg dest "$dest" '.Path == $dest' "$MOCK_CAPTURE" >/dev/null
    [[ "$dest/$stem.mkv" -ef "$radarr_moviefile_path" && "$dest/$stem.nfo" -ef "$radarr_movie_path/$stem.nfo" ]]
    cmp <(printf 'original\n') "$dest/$stem.nfo"
    [[ $(find "$dest/Subs" -type f | wc -l) == 4 ]]
    grep -Fq '6 Dateinamen' "$ROOT/transit-$CASE/_logs/"*.log
    echo "PASS: manual import via $mode uses the confirmed folder, verified NFO and both subtitle pairs"
  done
  # A previous partial handoff with another download ID remains protected.
  prior=("$ROOT/transit-$CASE/_state/"*.json)
  setup_case manual_previous
  mkdir -p "$ROOT/transit-$CASE/_state"
  jq --arg old "$stem" --arg path "$ROOT/transit-$CASE/$stem" \
    '.release=$old | .transitFolder=$old | .path=$path' "$prior" > "$ROOT/transit-$CASE/_state/${prior##*/}"
  export radarr_download_id='different-id'
  if bash "$HERE/radarr-import-chain.sh"; then exit 1; fi
  [[ $(wc -l < "$MOCK_CALLS") == "$((before+1))" ]]
  grep -Fq 'Offene Übergabe für dieselbe Videodatei' "$ROOT/transit-$CASE/_logs/"*.log
  echo 'PASS: new download ID cannot bypass an unresolved handoff'
)
echo 'All offline tests passed.'

#!/usr/bin/env bash
set -Eeuo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
fixture=$(mktemp -d)
trap 'rm -rf -- "${fixture:?}"' EXIT
mkdir -p "$fixture"/{radarr,sonarr,scripts,upload_cleanup/{radarr,sonarr}}
cp "$root/scripts/"{migrate-config,load-config,select-service}.sh "$fixture/scripts/"
cd "$fixture"
for app in radarr sonarr; do
    cat > "$app/uppollo.conf" <<'COMMON'
QBIT_URL='http://qbit.example.invalid'
QBIT_USER='test'
QBIT_PASS='literal $(false) $var with spaces'
API_KEY='test-only'
UPPOLLO_URL='http://test.invalid/api/upload'
COMMON
    printf 'TRANSIT_BASE=/transit/%s\n' "$app" >> "$app/uppollo.conf"
    printf 'TRANSIT_BASE=/old/%s\n' "$app" > "upload_cleanup/$app/cleanup.conf"
done
echo 'DRY_RUN=false' >> radarr/uppollo.conf
echo "RADARR_API_KEY='r-test'" >> radarr/uppollo.conf
echo "SONARR_API_KEY='s-test'" >> sonarr/uppollo.conf
loader="$PWD/scripts/load-config.sh"
(source "$loader" "$PWD/radarr"; [[ "$TRANSIT_BASE" == /transit/radarr ]])
(source "$loader" "$PWD/upload_cleanup/sonarr" cleanup; [[ "$TRANSIT_BASE" == /old/sonarr ]])
echo 'QBIT_PASS=other-test-only' >> sonarr/uppollo.conf
if bash scripts/migrate-config.sh >log 2>&1; then exit 1; fi
grep -q 'QBIT_PASS' log
if grep -Eq 'other-test-only|literal' log || [[ -e arrporter.conf ]]; then exit 1; fi
sed -i '$d' sonarr/uppollo.conf
bash scripts/migrate-config.sh
(source arrporter.conf; [[ "$SONARR_EXTRAS_ONLY" == false && "$SONARR_PACK_RECOVERY" == manual && "$SONARR_PACK_RECOVERY_DELAY" == 600 ]])
if bash scripts/migrate-config.sh; then exit 1; fi
(source "$loader" "$PWD/sonarr"; [[ "$DRY_RUN" == true && "$TRANSIT_BASE" == /transit/sonarr && "$SONARR_API_KEY" == s-test && ! -v RADARR_API_KEY && "$XREL_CHECK" == true ]])
(source "$loader" "$PWD/radarr"; [[ "$DRY_RUN" == false && "$RADARR_API_KEY" == r-test && ! -v SONARR_API_KEY ]])
(source "$loader" "$PWD/upload_cleanup/radarr" cleanup; [[ "$QBIT_PASS" == 'literal $(false) $var with spaces' && "$TRANSIT_BASE" == /transit/radarr && ! -v API_KEY && ! -v RADARR_API_KEY ]])
echo 'QBIT_PASS=rotated-test' >> arrporter.conf
(source "$loader" "$PWD/upload_cleanup/sonarr" cleanup; [[ "$QBIT_PASS" == rotated-test && "$TRANSIT_BASE" == /transit/sonarr ]])
(UPPOLLO_CONFIG="$PWD/radarr/uppollo.conf"; source "$loader" "$PWD/radarr"; [[ "$QBIT_PASS" != rotated-test ]])
echo 'SONARR_TRANSIT_BASE=/transit/radarr/nested' >> arrporter.conf
if (source "$loader" "$PWD/sonarr"); then exit 1; fi
echo 'PASS: Migration, Konflikte, Alt-Konfiguration, Dienstzuordnung und gemeinsame Cleanup-Zugangsdaten.'

# Exercise the shared legacy layout in a second checkout.
mkdir -p shared-install/scripts legacy/common
cp scripts/{migrate-config,select-service}.sh shared-install/scripts/
cat >legacy/common/uppollo.conf <<'COMMON'
API_KEY='test key with $ and spaces'
TRANSIT_BASE=/old/transit
RADARR_TRANSIT_BASE="$TRANSIT_BASE/movies"
RADARR_BLACKHOLE_BASE='/old/film downloads'
SONARR_TRANSIT_BASE="$TRANSIT_BASE/series"
CLIENT_XELAVIE_BASE='/old/custom target'
DRY_RUN=false
XREL_CHECK=false
SONARR_EXTRAS_ONLY=true
SONARR_PACK_RECOVERY=off
SONARR_PACK_RECOVERY_DELAY=900
COMMON
bash shared-install/scripts/migrate-config.sh --common legacy/common/uppollo.conf /old/blackhole
(
    source shared-install/arrporter.conf
    [[ "$API_KEY" == 'test key with $ and spaces' ]]
    [[ "$RADARR_TRANSIT_BASE" == /old/transit/movies && "$SONARR_TRANSIT_BASE" == /old/transit/series ]]
    [[ "$RADARR_DRY_RUN" == false && "$SONARR_DRY_RUN" == false ]]
    [[ "$XREL_CHECK" == false ]]
    [[ "$SONARR_EXTRAS_ONLY" == true ]]
    [[ "$SONARR_PACK_RECOVERY" == off && "$SONARR_PACK_RECOVERY_DELAY" == 900 ]]
    [[ "$SPECIAL_GROUP" == Xelavie && "$CLIENT_SPECIAL_BASE" == '/old/custom target' ]]
    [[ "$BLACKHOLE_BASE" == /old/blackhole ]]
    [[ "$RADARR_BLACKHOLE_BASE" == '/old/film downloads' ]]
)
echo 'PASS: Gemeinsame Altdatei einschließlich Sonderziel und dienstbezogener Transitpfade übernommen.'

# Run the real extras-only hook with no filters, service URLs or API keys.
cp "$root/sonarr/"{sonarr-uppollo.sh,sonarr_uppollo.py,sonarr_library.py} sonarr/
cp "$root/scripts/"{srrdb_check,subtitle_check,nfo_repair,xrel_check}.py scripts/
printf 'SONARR_TRANSIT_BASE=%q\nSONARR_EXTRAS_ONLY=true\nSONARR_DRY_RUN=false\n' "$PWD/work" > arrporter.conf
sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh | grep -q 'nur lokale Extras'
mkdir -p download 'series/Season 01'
printf 'episode' > 'series/Season 01/Renamed.mkv'
printf 'original' > download/Episode.nfo
sonarr_eventtype=Download sonarr_series_id=1 sonarr_download_id=test sonarr_series_path="$PWD/series" \
    sonarr_episodefile_paths="$PWD/series/Season 01/Renamed.mkv" sonarr_sourcepath="$PWD/download" \
    bash sonarr/sonarr-uppollo.sh
[[ download/Episode.nfo -ef 'series/Season 01/Episode.nfo' ]]
[[ ! -e work/download ]]
echo 'SONARR_EXTRAS_ONLY=invalid' >> arrporter.conf
if sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh; then exit 1; fi
echo 'PASS: Sonarr übernimmt lokale Extras ohne Upload-Konfiguration.'

# Run the same loader via standalone checkout and config/live. None of the
# credentials, flags or source paths of the defaults may leak into a profile.
mkdir -p config/instances/{radarr-4k,sonarr-anime} config/versions/demo
cp -r scripts sonarr radarr config/versions/demo/
ln -s ../../arrporter.conf config/versions/demo/arrporter.conf
ln -s versions/demo config/live
cat > arrporter.conf <<'COMMON'
RADARR_URL=http://default.invalid
RADARR_API_KEY=default
RADARR_BLACKHOLE_BASE=/default/movies
RADARR_FILTER_CONFIG=/default/filters
RADARR_TRANSIT_BASE=/data/transit/movies
RADARR_DRY_RUN=false
RADARR_AUTO_CLEANUP=true
RADARR_ENABLED=false
SONARR_TRANSIT_BASE=/data/transit/tv
SONARR_DRY_RUN=false
SONARR_API_KEY=default
BLACKHOLE_BASE=/default/tv
SONARR_PACK_RECOVERY=auto
QBIT_USER=shared
COMMON
mv arrporter.conf config/
ln -s config/arrporter.conf arrporter.conf
profile="$PWD/config/instances"
cat > "$profile/radarr-4k/settings.conf" <<'PROFILE'
RADARR_TRANSIT_BASE='/data/transit/movies 4k'
RADARR_URL='http://4k.invalid'
RADARR_API_KEY='four'
PROFILE
echo 'EXCLUDED_GROUPS=(Sample)' > "$profile/radarr-4k/filters.conf"
cat > "$profile/sonarr-anime/settings.conf" <<'PROFILE'
SONARR_TRANSIT_BASE='/data/transit/anime'
SONARR_EXTRAS_ONLY=true
PROFILE
for source_root in "$PWD" "$PWD/config/live"; do
    (
        export ARRPORTER_INSTANCE=radarr-4k
        source "$source_root/scripts/load-config.sh" "$source_root/radarr"
        [[ "$TRANSIT_BASE" == '/data/transit/movies 4k' && "$RADARR_API_KEY" == four &&
           "$RADARR_URL" == http://4k.invalid && "$DRY_RUN" == true && "$ARRPORTER_ENABLED" == true &&
           ! -v SONARR_API_KEY && ! -v RADARR_BLACKHOLE_BASE && ! -v RADARR_AUTO_CLEANUP &&
           "$FILTER_CONFIG" == "$profile/radarr-4k/filters.conf" && "$QBIT_USER" == shared ]]
    )
    (
        export ARRPORTER_INSTANCE=sonarr-anime
        source "$source_root/scripts/load-config.sh" "$source_root/sonarr"
        [[ "$TRANSIT_BASE" == /data/transit/anime && "$DRY_RUN" == true &&
           ! -v BLACKHOLE_BASE && ! -v SONARR_PACK_RECOVERY && ! -v SONARR_API_KEY ]]
    )
done
ARRPORTER_INSTANCE=sonarr-anime sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh | grep -q 'nur lokale Extras'
echo 'SONARR_ENABLED=false' >> "$profile/sonarr-anime/settings.conf"
ARRPORTER_INSTANCE=sonarr-anime sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh | grep -q 'Instanz deaktiviert'
cp "$root/radarr/radarr-uppollo.sh" radarr/
radarr_eventtype=Download bash radarr/radarr-uppollo.sh | grep -q 'Instanz deaktiviert'
echo 'touch unexpected' >> "$profile/sonarr-anime/settings.conf"
(ARRPORTER_INSTANCE=radarr-4k; source "$loader" "$PWD/upload_cleanup/radarr" cleanup
 [[ "$TRANSIT_BASE" == '/data/transit/movies 4k' && ! -v RADARR_API_KEY && ! -e unexpected ]])
for bad in radarr-missing sonarr-anime 'radarr-../4k'; do
    if (ARRPORTER_INSTANCE=$bad; source "$loader" "$PWD/radarr"); then exit 1; fi
done
if (ARRPORTER_INSTANCE=radarr-4k UPPOLLO_CONFIG="$PWD/radarr/uppollo.conf"; source "$loader" "$PWD/radarr"); then exit 1; fi
for invalid in /data/transit/movies /data/transit/tv/sub /data/transit /data/transit/anime; do
    printf 'RADARR_TRANSIT_BASE=%s\n' "$invalid" > "$profile/radarr-4k/settings.conf"
    if (ARRPORTER_INSTANCE=radarr-4k; source "$loader" "$PWD/radarr"); then exit 1; fi
done
echo 'RADARR_TRANSIT_BASE=/data/transit/movies' > "$profile/radarr-4k/settings.conf"
if (source "$loader" "$PWD/radarr"); then exit 1; fi
[[ ! -e unexpected ]]
echo 'PASS: Instanztrennung für beide Hooks, individuelle Filter, Abschaltung und Transitgrenzen.'

#!/usr/bin/env bash
# Offline. Run as a normal user or as root in an isolated CI/container test.
set -Eeuo pipefail
umask 077
root=$(cd -P -- "$(dirname -- "$0")/.." && pwd)
sandbox=$(mktemp -d)
trap 'rm -rf -- "${sandbox:?}"' EXIT
args=()
expected="$(id -u):$(id -g)"
if (( EUID == 0 )); then
    expected=99:100
    args=("$expected")
fi

fixture() {
    cd -- "$sandbox"
    mkdir -p "$1"/{scripts,radarr,sonarr}
    cd -- "$1"
    cp -- "$root/scripts/prepare-ui.sh" scripts/
    printf '%s\n' 'API_KEY=private-sentinel' 'touch should-not-exist' > arrporter.conf
    printf '%s' 'untouched without trailing newline' > radarr/filters.conf
    printf '%s\n' 'SONARR_TEST=true' > sonarr/filters.conf
}
reject() {
    if bash scripts/prepare-ui.sh "$@" > result 2>&1; then
        echo 'FAIL: Ungültige Konfiguration akzeptiert.' >&2
        exit 1
    fi
    if grep -Fq private-sentinel result || [[ -e should-not-exist ]]; then exit 1; fi
}
prepare() {
    bash scripts/prepare-ui.sh "${args[@]}" > result 2>&1 || { cat result >&2; exit 1; }
    if grep -Fq private-sentinel result || [[ -e should-not-exist ]]; then exit 1; fi
}
unchanged() {
    [[ ! -L arrporter.conf && ! -L radarr/filters.conf ]]
    [[ -z $(find . -maxdepth 1 -name 'backup-ui-*' -print -quit) ]]
}

fixture valid
reject 'invalid'
reject '0:0'
reject '0:100'
reject '99:0'
reject '99:100;touch should-not-exist'
reject '1:2' '3:4'
reject '4294967295:100'
if (( EUID == 0 )); then reject; fi
unchanged
original=$(stat -c '%u:%g:%a' -- . scripts radarr sonarr)
prepare
backups=(backup-ui-*)
[[ ${#backups[@]} == 1 && -d "${backups[0]}" ]]
backup=${backups[0]}
[[ $(stat -c %a -- "$backup") == 700 ]]
[[ $(stat -c '%u:%g:%a' -- . scripts radarr sonarr) == "$original" ]]
[[ $(readlink -- arrporter.conf) == config/arrporter.conf ]]
for svc in radarr sonarr; do
    [[ $(readlink -- "$svc/filters.conf") == "../config/$svc/filters.conf" ]]
done
for dir in config config/radarr config/sonarr; do
    [[ $(stat -c '%u:%g:%a' -- "$dir") == "$expected:700" ]]
done
for file in arrporter.conf radarr/filters.conf sonarr/filters.conf; do
    [[ $(stat -c '%u:%g:%a:%h' -- "config/$file") == "$expected:600:1" ]]
    [[ $(stat -c '%a:%h' -- "$backup/$file") == 600:1 ]]
    cmp -s -- "$file" "$backup/$file"
done
printf '%s' 'untouched without trailing newline' | cmp -s - radarr/filters.conf
printf 'modified\n' > config/radarr/filters.conf
prepare
[[ $(cat radarr/filters.conf) == modified ]]
[[ $(cat "$backup/radarr/filters.conf") == 'untouched without trailing newline' ]]
again=(backup-ui-*)
[[ ${#again[@]} == 1 ]]
# Recreate a pre-switch state. Identical pending files can converge safely.
rm -- arrporter.conf
cp -- "$backup/arrporter.conf" arrporter.conf
prepare
[[ $(readlink -- arrporter.conf) == config/arrporter.conf ]]

fixture optional
rm -- radarr/filters.conf
prepare
[[ ! -e config/radarr/filters.conf && ! -L radarr/filters.conf ]]
printf '%s' newer > radarr/filters.conf
prepare
[[ $(readlink -- radarr/filters.conf) == ../config/radarr/filters.conf ]]
[[ $(cat radarr/filters.conf) == newer ]]

fixture conflict
mkdir -m 700 -- config config/radarr config/sonarr
printf 'existing' > config/arrporter.conf
if (( EUID == 0 )); then chown "$expected" config config/{radarr,sonarr} config/arrporter.conf; fi
reject "${args[@]}"
unchanged
[[ $(cat config/arrporter.conf) == existing ]]

fixture missing
rm -- arrporter.conf
reject "${args[@]}"
unchanged
[[ ! -e config ]]

fixture wrongmode
prepare
chmod 644 -- config/arrporter.conf
reject "${args[@]}"
[[ $(stat -c %a -- config/arrporter.conf) == 644 ]]

fixture links
ln -s -- radarr config
reject "${args[@]}"
unchanged
rm -- config sonarr/filters.conf
ln -s -- ../arrporter.conf sonarr/filters.conf
reject "${args[@]}"
unchanged
rm -- sonarr/filters.conf
ln -- arrporter.conf sonarr/filters.conf
reject "${args[@]}"
unchanged
rm -- sonarr/filters.conf
mkfifo sonarr/filters.conf
reject "${args[@]}"
unchanged

fixture lock
exec 9< arrporter.conf
flock -n 9
reject "${args[@]}"
unchanged
exec 9<&-
[[ ! -e config ]]
echo 'PASS: UI-Vorbereitung, Berechtigungen, Sicherung, Wiederholung, Konflikte, Sperren und Linkschutz.'

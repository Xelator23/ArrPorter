#!/usr/bin/env bash
# Build the versioned local image, then prepare one DockerMan user template.
set -Eeuo pipefail
umask 077
cd -- "$(dirname -- "$0")/../.."
root=$(pwd -P)
version=$(<VERSION)
uid=${ARRPORTER_UID:-99}
gid=${ARRPORTER_GID:-100}
address=${ARRPORTER_HOST:-}
port=${ARRPORTER_PORT:-8781}
data=${ARRPORTER_DATA:-/mnt/user/data}
dir=/boot/config/plugins/dockerMan/templates-user
target=$dir/my-ArrPorter.xml
fail() { printf 'Fehler: %s\n' "$*" >&2; exit 1; }
[[ -f /etc/unraid-version && -d /boot/config/plugins ]] || fail 'Im Unraid-Terminal ausführen.'
[[ $EUID == 0 ]] || fail 'Der Unraid-Installer benötigt das Root-Terminal.'
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail 'VERSION prüfen.'
[[ "$uid" =~ ^[1-9][0-9]{0,8}$ && "$gid" =~ ^[1-9][0-9]{0,8}$ ]] || fail 'UID und GID des Dienstes angeben.'
[[ "$root" =~ ^/[a-zA-Z0-9_./-]+$ && "$data" =~ ^/[a-zA-Z0-9_./-]+$ &&
   "$data" != / && -d "$data" && "$(realpath -e -- "$data")" == "$data" ]] || fail 'Projekt- und Datenpfade prüfen.'
[[ "$port" =~ ^[1-9][0-9]{3,4}$ ]] && ((port >= 1024 && port <= 65535)) || fail 'Ungültiger Port.'
docker info >/dev/null || fail 'Docker läuft nicht.'
if [[ -z "$address" ]]; then
    suggestion=$(ip -4 -o addr show dev br0 scope global 2>/dev/null | awk 'NR==1 {split($4,a,"/");print a[1]}' || true)
    printf 'HTTP ohne Anmeldung. Alle Geräte mit Zugriff können Einstellungen ändern und Übergaben auslösen.\n'
    printf 'Heimnetz-IP von Unraid%s: ' "${suggestion:+ [Enter für $suggestion]}"
    read -r address
    address=${address:-$suggestion}
fi
[[ "$address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ && "$address" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]] || fail 'Private IPv4-Adresse angeben.'
ip -4 -o addr show scope global | awk -v ip="$address" '{split($4,a,"/");if (a[1]==ip) ok=1} END{exit !ok}' || fail 'IP gehört nicht zum Unraid-Host.'
if [[ -e "$target" || -L "$target" ]]; then
    [[ -f "$target" && ! -L "$target" ]] && grep -q '<Repository>arrporter-ui:' "$target" || fail 'Vorhandene fremde Vorlage bleibt unverändert.'
elif docker container inspect ArrPorter >/dev/null 2>&1; then
    fail 'Container ArrPorter existiert ohne passende Vorlage. Bitte zuerst prüfen.'
fi
[[ -r arrporter.conf && -r .dockerignore ]] || fail 'Zuerst arrporter.conf einrichten und .dockerignore prüfen.'
grep -Fq "<Repository>arrporter-ui:$version</Repository>" deploy/unraid/ArrPorter.xml || fail 'Image-Version stimmt nicht mit VERSION überein.'
docker build -t "arrporter-ui:$version" .
bash scripts/prepare-ui.sh "$uid:$gid"
docker run --rm --network none --read-only --cap-drop ALL --user "$uid:$gid" \
    --mount "type=bind,src=$root/config,dst=/app/config,readonly" \
    "arrporter-ui:$version" --version
if [[ -f "$target" ]]; then
    echo "Bestehende Vorlage unverändert. In Unraid → Docker → ArrPorter → Edit das Repository arrporter-ui:$version einstellen und den Container mit dem neuen Image neu erstellen."
    exit 0
fi
mkdir -p -- "$dir"
(
    set -o noclobber
    sed -e "s|127\.0\.0\.1:8781|$address:$port|g" \
        -e "s|127\.0\.0\.1|$address|g" \
        -e "s|--user=99:100|--user=$uid:$gid|g" \
        -e "s|/mnt/user/appdata/scripts/arrporter/config|$root/config|g" \
        -e "s|/mnt/user/data\\([\"<]\\)|$data\\1|g" deploy/unraid/ArrPorter.xml > "$target"
)
printf '\nUnraid → Docker → Add Container → Template → ArrPorter → Apply\n'
printf 'ArrPorter v%s · http://%s:%s/ · nur im vertrauenswürdigen Heimnetz verwenden.\n' "$version" "$address" "$port"

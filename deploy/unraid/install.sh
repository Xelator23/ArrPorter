#!/usr/bin/env bash
# Prepare a DockerMan user template, preserving existing user settings.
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
if [[ -e "$target" || -L "$target" ]]; then
    [[ -f "$target" && ! -L "$target" ]] && grep -Eq '<Repository>(arrporter-ui|ghcr.io/xelator23/arrporter):(latest|[0-9]+\.[0-9]+\.[0-9]+)</Repository>' "$target" || fail 'Vorhandene fremde Vorlage bleibt unverändert.'
elif docker container inspect ArrPorter >/dev/null 2>&1; then
    fail 'Container ArrPorter existiert ohne passende Vorlage. Bitte zuerst prüfen.'
fi
[[ -r .dockerignore ]] || fail '.dockerignore prüfen.'
if [[ ! -e arrporter.conf && ! -L arrporter.conf && ! -e config && ! -e "$target" ]]; then
    bash scripts/initialize.sh
fi
[[ -r arrporter.conf ]] || fail 'Vorhandene Konfiguration prüfen.'
image=ghcr.io/xelator23/arrporter:latest
grep -Fq "<Repository>$image</Repository>" deploy/unraid/ArrPorter.xml || fail 'Container-Image in Vorlage prüfen.'
if [[ ! -f "$target" ]]; then
    if [[ -z "$address" ]]; then
        suggestion=$(ip -4 -o addr show dev br0 scope global 2>/dev/null | awk 'NR==1 {split($4,a,"/");print a[1]}' || true)
        printf 'HTTP ohne Anmeldung. Alle Geräte mit Zugriff können Einstellungen ändern und Übergaben auslösen.\n'
        printf 'Heimnetz-IP von Unraid%s: ' "${suggestion:+ [Enter für $suggestion]}"
        read -r address
        address=${address:-$suggestion}
    fi
    [[ "$address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ && "$address" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]] || fail 'Private IPv4-Adresse angeben.'
    ip -4 -o addr show scope global | awk -v ip="$address" '{split($4,a,"/");if (a[1]==ip) ok=1} END{exit !ok}' || fail 'IP gehört nicht zum Unraid-Host.'
fi
case "${1:-}" in
    '') docker pull "$image" || fail 'Image nicht abrufbar. Alternativ mit bash deploy/unraid/install.sh --local aus dem Projekt bauen.' ;;
    --local)
        image=arrporter-ui:latest
        docker build -t "arrporter-ui:$version" -t "$image" .
        ;;
    *) fail 'Aufruf: bash deploy/unraid/install.sh [--local]' ;;
esac
docker run --rm --network none --read-only --cap-drop ALL --user "$uid:$gid" "$image" --version
bash scripts/prepare-ui.sh "$uid:$gid"
echo 'Nach dem Start config/live prüfen und die beiden Skriptpfade wie in docs/WEBUI.md umstellen.'
if [[ -f "$target" ]]; then
    echo "Bestehende Vorlage unverändert. Unraid → Docker → ArrPorter → Edit → Repository auf $image einstellen."
    if [[ "$image" == arrporter-ui:* ]]; then
        echo 'Unter Extra Parameters --pull=never setzen und mit Apply neu erstellen.'
    else
        echo 'In der erweiterten Ansicht unter Extra Parameters nur --pull=never entfernen und mit Apply neu erstellen.'
    fi
    exit 0
fi
template=()
if [[ "$image" == arrporter-ui:* ]]; then
    template=(-e 's|ghcr.io/xelator23/arrporter:latest|arrporter-ui:latest|' -e 's|</ExtraParams>| --pull=never</ExtraParams>|' -e 's|<Registry>.*</Registry>|<Registry/>|')
fi
mkdir -p -- "$dir"
(
    set -o noclobber
    sed "${template[@]}" -e "s|127\.0\.0\.1:8781|$address:$port|g" \
        -e "s|127\.0\.0\.1|$address|g" \
        -e "s|--user=99:100|--user=$uid:$gid|g" \
        -e "s|/mnt/user/appdata/scripts/arrporter/config|$root/config|g" \
        -e "s|/mnt/user/data\\([\"<]\\)|$data\\1|g" deploy/unraid/ArrPorter.xml > "$target"
)
printf '\nUnraid → Docker → Add Container → Template → ArrPorter → Apply\n'
printf 'ArrPorter v%s · http://%s:%s/ · nur im vertrauenswürdigen Heimnetz verwenden.\n' "$version" "$address" "$port"

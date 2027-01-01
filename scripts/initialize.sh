#!/usr/bin/env bash
# First-time setup. Never overwrite or merge with an existing installation.
set -Eeuo pipefail
umask 077
unset CDPATH
cd -P -- "$(dirname -- "$0")/.."
fail() { printf '%s\n' "$*" >&2; exit 1; }
for entry in config instances arrporter.conf radarr/filters.conf sonarr/filters.conf radarr/uppollo.conf sonarr/uppollo.conf; do
    [[ ! -e "$entry" && ! -L "$entry" ]] || fail 'Vorhandene Installation erkannt. Keine Einstellungen überschrieben.'
done
for folder in radarr sonarr; do
    [[ -d "$folder" && ! -L "$folder" ]] || fail 'Ungültiges Dienstverzeichnis.'
done
for dest in arrporter.conf radarr/filters.conf sonarr/filters.conf; do
    [[ -f "$dest.example" && ! -L "$dest.example" && -s "$dest.example" ]] || fail "Vorlage fehlt: $dest.example"
done
set -o noclobber
for dest in arrporter.conf radarr/filters.conf sonarr/filters.conf; do
    cat -- "$dest.example" > "$dest"
done
echo 'Grundeinstellungen im Testmodus angelegt. Zugangsdaten in der Weboberfläche oder in arrporter.conf eintragen.'

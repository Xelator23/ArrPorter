#!/usr/bin/env bash
# Move only private configuration into the directory mounted by the optional UI.
# Do not source config files, even for validation. Only their bytes matter here.
set -Eeuo pipefail
set +x
umask 077
unset CDPATH
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
(( $# <= 1 )) || fail 'Aufruf: bash scripts/prepare-ui.sh [UID:GID]'
if (( $# == 0 )); then
    (( EUID != 0 )) || fail 'Als root die UID:GID der Dienste angeben, z. B. bash scripts/prepare-ui.sh 99:100.'
    owner="$(id -u):$(id -g)"
else
    owner=$1
fi
[[ "$owner" =~ ^[1-9][0-9]{0,9}:[1-9][0-9]{0,9}$ ]] || fail 'Numerische UID:GID eines Dienstkontos ohne root-Rechte erwartet.'
uid=${owner%:*}
gid=${owner#*:}
(( uid < 4294967295 && gid < 4294967295 )) || fail 'Ungültige UID:GID.'
if (( EUID != 0 )); then
    [[ "$EUID" == "$uid" && " $(id -G) " == *" $gid "* ]] || fail 'Besitzerwechsel nur als root möglich.'
fi
[[ ! -L "$0" ]] || fail 'Das Installationsskript darf kein Symlink sein.'
cd -P -- "$(dirname -- "$0")/.."
[[ -d scripts && ! -L scripts && -f scripts/prepare-ui.sh ]] || fail 'Ungültiger Projektordner.'
# Lock the checkout itself, never a user-controllable lockfile.
exec 8< .
flock -n 8 || fail 'Eine Vorbereitung läuft bereits oder der Projektordner kann nicht gesperrt werden.'

device=$(stat -c %d -- .)
regular() { [[ ! -L "$1" && -f "$1" && -r "$1" && $(stat -c '%d:%h' -- "$1") == "$device:1" ]]; }
private_file() { regular "$1" && [[ $(stat -c %u:%g:%a -- "$1") == "$owner:600" ]]; }
# sources.json may be created or atomically replaced by the UI. Coordinate
# with the writer on the directory inode, including while publishing it.
lock_config_dir() {
    [[ ! -L "$1" && -d "$1" ]] || fail "Ungültiger Konfigurationsordner: $1"
    exec 7< "$1"
    flock -n 7 || fail 'Die UI-Konfiguration wird gerade bearbeitet oder lässt sich nicht sperren.'
}
check_config_dirs() {
    local dir
    [[ config -ef /proc/self/fd/7 ]] || fail 'Konfigurationsordner inzwischen ersetzt.'
    for dir in config config/radarr config/sonarr; do
        [[ ! -L "$dir" && -d "$dir" && $(stat -c %d:%u:%g:%a -- "$dir") == "$device:$owner:700" ]] ||
            fail "Bitte $dir prüfen. Vorhandene Ordner müssen lokal im Projekt liegen und $owner mit Modus 700 gehören."
    done
}
signature() { stat -c '%d:%i:%s:%y:%z' -- "$1"; }
check_original() {
    local src=$1
    regular "$src" && [[ $(signature "$src") == "$2" ]] ||
        fail "$src wurde inzwischen geändert. Keine weiteren Dateien werden umgestellt."
}
for dir in radarr sonarr; do
    [[ ! -L "$dir" && ( ! -e "$dir" || ( -d "$dir" && $(stat -c %d -- "$dir") == "$device" ) ) ]] ||
        fail "Unsicherer Ordner oder anderes Dateisystem: $dir"
done
established=false
if [[ -e config || -L config ]]; then
    established=true
    lock_config_dir config
    check_config_dirs
fi

# Native installations keep profiles next to arrporter.conf. Preserve their
# executable hooks and the old path. Never follow links or change ownership
# of a script tree supplied by another account.
check_instances() {
    local unsafe
    [[ -d "$1" && ! -L "$1" && $(stat -c %d -- "$1") == "$device" ]] ||
        fail 'Ungültiges Instanzverzeichnis.'
    unsafe=$(find -P "$1" -xdev \( ! -uid "$uid" -o ! -gid "$gid" -o ! \( \
        \( -type d -perm 0700 \) -o \( -type f -links 1 \( -perm 0600 -o -perm 0700 \) \) \
        \) \) -printf x -quit) || fail 'Instanzverzeichnis nicht lesbar.'
    [[ -z "$unsafe" ]] || fail "Instanzen prüfen: $owner, Ordner und Skripte 0700, Dateien 0600, keine Links."
}
same_instances() {
    check_instances instances
    check_instances "$1"
    diff -qr --no-dereference instances "$1" >/dev/null || fail 'Konflikt mit vorhandenen Instanzen.'
}
migrate_instances=false
link_instances=false
if [[ -L instances ]]; then
    IFS= read -r -d '' target < <(readlink -z -- instances) || fail 'Unlesbarer Instanzlink.'
    [[ "$target" == config/instances ]] || fail 'Fremder Link für Instanzen.'
    check_instances config/instances
elif [[ -e instances ]]; then
    check_instances instances
    exec 6< instances
    flock -n 6 || fail 'Instanzen werden gerade bearbeitet.'
    if [[ -e config/instances || -L config/instances ]]; then same_instances config/instances; fi
    migrate_instances=true
elif [[ -e config/instances || -L config/instances ]]; then
    check_instances config/instances
    # Also recover from interruption between backing up instances and linking it.
    link_instances=true
fi

# Switch the shared file last. Until then legacy hooks can still read every file.
files=(radarr/filters.conf sonarr/filters.conf sources.json arrporter.conf)
links=(../config/radarr/filters.conf ../config/sonarr/filters.conf config/sources.json config/arrporter.conf)
declare -a pending=() signatures=()
for i in "${!files[@]}"; do
    src=${files[i]}
    dst=config/$src
    if [[ -L "$src" ]]; then
        IFS= read -r -d '' target < <(readlink -z -- "$src") || fail "Unlesbarer Link: $src"
        [[ "$target" == "${links[i]}" ]] && private_file "$dst" || fail "Fremder Link oder ungültiges Ziel: $src"
    elif [[ ! -e "$src" ]]; then
        [[ "$src" != arrporter.conf ]] || fail 'arrporter.conf fehlt. Zuerst die Skriptinstallation einrichten.'
        # A UI first used in Docker writes sources.json only inside config/.
        # Only a pre-existing native file needs a compatibility symlink.
        if [[ -e "$dst" || -L "$dst" ]]; then
            [[ "$src" == sources.json ]] && private_file "$dst" || fail "Unklarer vorhandener Eintrag: $dst"
        fi
    else
        regular "$src" || fail "Nur reguläre, lesbare Einzeldateien sind zulässig: $src"
        [[ -w "$(dirname -- "$src")" ]] || fail "Übergeordneter Ordner nicht beschreibbar: $src"
        # Cooperate with an active settings editor. Hold all file descriptors until exit.
        exec {fd}< "$src"
        flock -n "$fd" || fail "Datei wird gerade bearbeitet: $src"
        [[ ! -L "$src" && "$src" -ef /proc/self/fd/$fd ]] || fail "Quelldatei inzwischen ersetzt: $src"
        signatures[i]=$(signature "$src")
        if [[ -e "$dst" || -L "$dst" ]]; then
            # A previous interruption after publishing the config tree is recoverable.
            private_file "$dst" && cmp -s -- "$src" "$dst" || fail "Konflikt mit vorhandenem Ziel: $dst"
        fi
        pending+=("$i")
    fi
done
if (( ${#pending[@]} == 0 )) && [[ "$migrate_instances" == false ]]; then
    if [[ "$link_instances" == true ]]; then ln -sT -- config/instances instances; fi
    echo "OK: UI-Konfiguration für $owner ist bereits eingerichtet."
    exit 0
fi

backup=$(mktemp -d -- backup-ui-XXXXXXXX)
chmod 00700 -- "$backup"
printf 'Sicherung im Projektordner: %s\n' "$backup"
stage=$backup/.pending
mkdir -m 700 -- "$stage" "$stage/radarr" "$stage/sonarr" "$backup/radarr" "$backup/sonarr"
if [[ "$migrate_instances" == true && ! -e config/instances ]]; then
    cp -a -- instances "$stage/instances"
    same_instances "$stage/instances"
fi
for i in "${pending[@]}"; do
    src=${files[i]}
    check_original "$src" "${signatures[i]}"
    cp -P -- "$src" "$backup/$src"
    regular "$backup/$src" || fail "Unsichere Sicherung: $src"
    chmod 600 -- "$backup/$src"
    cp -P -- "$backup/$src" "$stage/$src"
    chmod 600 -- "$stage/$src"
    chown --no-dereference -- "$owner" "$stage/$src"
    private_file "$stage/$src" && cmp -s -- "$src" "$stage/$src" || fail "Kopie von $src nicht verifiziert."
    ln -s -- "${links[i]}" "$backup/.link-$i"
done
# No active file has been changed. Publish the entire new directory in a single rename.
if [[ "$established" == false ]]; then
    [[ ! -e config && ! -L config ]] || fail 'config wurde gleichzeitig angelegt.'
    lock_config_dir "$stage"
    chown --no-dereference -- "$owner" "$stage/radarr" "$stage/sonarr" "$stage"
    mv -nT -- "$stage" config
    [[ ! -e "$stage" ]] || fail 'config wurde gleichzeitig angelegt.'
else
    # Later installations may add a missing filter or native UI sources.
    if [[ "$migrate_instances" == true && -d "$stage/instances" ]]; then
        check_config_dirs
        mv -nT -- "$stage/instances" config/instances
        [[ ! -e "$stage/instances" ]] || fail 'Instanzziel inzwischen angelegt.'
    fi
    for i in "${pending[@]}"; do
        check_config_dirs
        src=${files[i]}
        if [[ ! -e "config/$src" && ! -L "config/$src" ]]; then
            mv -nT -- "$stage/$src" "config/$src"
            [[ ! -e "$stage/$src" ]] || fail "Ziel inzwischen angelegt: config/$src"
        else
            rm -- "$stage/$src"
        fi
    done
    rmdir -- "$stage/radarr" "$stage/sonarr" "$stage"
fi
check_config_dirs
if [[ "$migrate_instances" == true ]]; then same_instances config/instances; fi
for i in "${pending[@]}"; do
    src=${files[i]}
    check_original "$src" "${signatures[i]}"
    private_file "config/$src" && cmp -s -- "$backup/$src" "config/$src" ||
        fail "Ziel inzwischen geändert: config/$src"
done
# Each link replaces its original atomically. An interrupted run is safe to repeat.
for i in "${pending[@]}"; do
    src=${files[i]}
    check_original "$src" "${signatures[i]}"
    mv -fT -- "$backup/.link-$i" "$src"
done
if [[ "$migrate_instances" == true ]]; then
    same_instances config/instances
    [[ instances -ef /proc/self/fd/6 ]] || fail 'Instanzverzeichnis inzwischen ersetzt.'
    mv -nT -- instances "$backup/instances"
    [[ "$backup/instances" -ef /proc/self/fd/6 ]] || fail 'Sicherung der Instanzen fehlgeschlagen.'
    link_instances=true
fi
if [[ "$link_instances" == true ]]; then ln -sT -- config/instances instances; fi
printf 'OK: Konfiguration für %s vorbereitet. Nur config/ für die UI schreibbar einbinden.\n' "$owner"

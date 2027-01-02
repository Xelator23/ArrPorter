#!/usr/bin/env python3
"""Optionally publish an immutable set of service hooks, without sourcing any config."""
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[1]

# Copy only runtime dependencies from the image. Never walk the build context
# looking for scripts, and never export the UI, host installer or private files.
FILES_1_2_0 = (
    'VERSION',
    'scripts/load-config.sh', 'scripts/select-service.sh', 'scripts/auto_cleanup.py',
    'scripts/client_label.py', 'scripts/srrdb_check.py', 'scripts/xrel_check.py',
    'radarr/radarr-import-chain.sh', 'radarr/radarr-uppollo.sh', 'radarr/radarr_move_extras.sh',
    'radarr/radarr_extras.py', 'radarr/radarr_transit.py', 'radarr/uppollo_connection_test.py',
    'sonarr/sonarr-uppollo.sh', 'sonarr/sonarr_uppollo.py', 'sonarr/sonarr_library.py',
    'sonarr/pack_recovery.py', 'sonarr/pack_verify.py', 'sonarr/recovery_mode.py',
    'sonarr/uppollo_connection_test.py',
    'upload_cleanup/automatic.sh', 'upload_cleanup/run-local.sh',
    'upload_cleanup/radarr/radarr_transit.py',
    'upload_cleanup/sonarr/cleanup_single_file.py', 'upload_cleanup/sonarr/cleanup_duplicates.py',
    'upload_cleanup/sonarr/cleanup_support.py',
    *(f'upload_cleanup/{app}/{item}' for app in ('radarr', 'sonarr') for item in (
        'auto-cleanup-unraid.sh', 'cleanup-confirmed.sh', 'cleanup-duplicates.sh', 'uppollo-completions.awk')),
)
FILES_1_2_4 = (*FILES_1_2_0, 'scripts/subtitle_check.py')
FILES_1_3_1 = (*FILES_1_2_4, 'scripts/nfo_repair.py')
FILES_1_3_4 = (*FILES_1_3_1, 'scripts/srrdb_lookup.py', 'radarr/radarr_release.py')
FILES = FILES_1_3_4
# Only installed snapshots use historical manifests. For 1.3.x pin the actual
# releases so builds with other contents must still include all current files.
PREVIOUS_MANIFESTS = {
    **dict.fromkeys(('1.2.0', '1.2.1', '1.2.2', '1.2.3'), FILES_1_2_0),
    **dict.fromkeys(('1.2.4', '1.2.5', '1.3.0-c2e5350a4cf666a8'), FILES_1_2_4),
    **dict.fromkeys(('1.3.1-1d02f80f4a5f460f', '1.3.2-68ac5aa06b49299c',
                     '1.3.3-5d078636262e306a'), FILES_1_3_1),
    '1.3.4-83927998aa9c65f0': FILES_1_3_4,
    '1.3.5-910004d3621234c0': FILES_1_3_4,
    '1.3.6-32c2aa025effe9c1': FILES_1_3_4,
}
LINKS = {'arrporter.conf': '../../arrporter.conf',
         'radarr/filters.conf': '../../../radarr/filters.conf',
         'sonarr/filters.conf': '../../../sonarr/filters.conf'}
DIRS = ('scripts', 'radarr', 'sonarr', 'upload_cleanup', 'upload_cleanup/radarr', 'upload_cleanup/sonarr')
VERSION = r'[0-9]+\.[0-9]+\.[0-9]+'
TARGET = re.compile(rf'versions/({VERSION}-[a-f0-9]{{16}})')
INVALID = 'Hook-Version wurde verändert oder enthält unbekannte Dateien.'
PRIVATE = 'Bitte Eigentümer und Rechte von config/ (0700) und den drei .conf-Dateien (0600) prüfen.'
FOREIGN = 'config/live ist kein unveränderter ArrPorter-Link. Vorhandenes Ziel bleibt erhalten.'


class Skip(Exception):
    pass


def require(condition, reason=INVALID):
    if not condition:
        raise Skip(reason)


def private(path, directory, device):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    require(kind and st.st_uid == os.geteuid() and st.st_dev == device
            and stat.S_IMODE(st.st_mode) == (0o700 if directory else 0o600), PRIVATE)


def check_config(config, fd):
    st = os.fstat(fd)
    require(os.path.samestat(config.lstat(), st), PRIVATE)
    private(config, True, st.st_dev)
    for name in ('radarr', 'sonarr', *LINKS):
        try:
            private(config / name, name not in LINKS, st.st_dev)
        except FileNotFoundError:
            raise Skip(f'Für beide Hooks wird config/{name} benötigt. Bitte die Konfiguration vorbereiten.') from None
    return st.st_dev


def mode(name):
    return 0o755 if name.endswith('.sh') else 0o644


def contents(folder, device=None, *, files=FILES):
    """Read regular files only. Reject changed permissions and extra snapshot entries."""
    if device is not None:
        expected = set(files) | set(LINKS) | set(DIRS)
        for directory in ('', *DIRS):
            parent = folder / directory
            private(parent, True, device)
            with os.scandir(parent) as entries:
                for entry in entries:
                    name = f'{directory}/{entry.name}' if directory else entry.name
                    require(name in expected, 'Die Hook-Version enthält einen unerwarteten Eintrag.')
                    expected.remove(name)
        require(not expected, 'In der Hook-Version fehlen erwartete Dateien oder Links.')
        for name, target in LINKS.items():
            path = folder / name
            st = path.lstat()
            require(stat.S_ISLNK(st.st_mode) and st.st_uid == os.geteuid() and st.st_nlink == 1
                    and os.readlink(path) == target)
    data = {}
    for name in files:
        path = folder / name
        st = path.lstat()
        require(path.resolve() == path and stat.S_ISREG(st.st_mode) and st.st_nlink == 1
                and 0 < st.st_size <= 4 * 1024 * 1024)
        if device is not None:
            require(st.st_uid == os.geteuid() and st.st_dev == device and stat.S_IMODE(st.st_mode) == mode(name))
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            require(os.path.samestat(st, os.fstat(stream.fileno())))
            data[name] = stream.read(st.st_size + 1)
            require(len(data[name]) == st.st_size)
    return data


def release_name(data):
    version = data['VERSION'].decode('ascii').removesuffix('\n')
    require(len(version) <= 48 and re.fullmatch(VERSION, version), 'VERSION ist ungültig.')
    digest = hashlib.sha256()
    for name, body in sorted(data.items()):
        digest.update(name.encode('ascii') + b'\0' + len(body).to_bytes(8, 'big'))
        digest.update(body)
    return version + '-' + digest.hexdigest()[:16]


def installed_files(snapshot):
    version = snapshot.partition('-')[0]
    return PREVIOUS_MANIFESTS.get(snapshot, PREVIOUS_MANIFESTS.get(version, FILES))


def active(config, device):
    link = config / 'live'
    try:
        st = link.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISLNK(st.st_mode) and st.st_uid == os.geteuid() and st.st_nlink == 1, FOREIGN)
    match = TARGET.fullmatch(os.readlink(link))
    require(match, FOREIGN)
    private(config / 'versions', True, device)
    # The target selects the file list only. Verify VERSION and the digest
    # against that same target on both checks before replacing live.
    files = installed_files(match[1])
    require(release_name(contents(config / match[0], device, files=files)) == match[1],
            'Version oder Prüfsumme der installierten Hooks stimmt nicht mit dem Ordnernamen überein.')
    return match[0], st.st_ino, st.st_ctime_ns


def stage(versions, name, data, device):
    dest = versions / name
    if not os.path.lexists(dest):
        # If interrupted before rename, leave the private staging directory
        # detached. Never recursively delete anything in the user's mount.
        work = Path(tempfile.mkdtemp(prefix='.staging-', dir=versions))
        for subdir in DIRS:
            (work / subdir).mkdir(mode=0o700)
        for filename, body in data.items():
            with (work / filename).open('xb') as stream:
                stream.write(body)
                stream.flush()
                os.fchmod(stream.fileno(), mode(filename))
                os.fsync(stream.fileno())
        for filename, target in LINKS.items():
            (work / filename).symlink_to(target)
        require(not os.path.lexists(dest))
        work.rename(dest)
    # A previous installation or a manual change must never be patched in place.
    require(contents(dest, device) == data)


def publish(root):
    if os.name != 'posix' or os.geteuid() == 0:
        raise Skip('Nur unter Linux mit einem Dienstkonto ohne Root-Rechte möglich.')
    import fcntl

    config = root / 'config'
    require(config.is_dir() and config.resolve() == config,
            'Privaten Ordner config/ mit scripts/prepare-ui.sh vorbereiten und als /app/config einbinden.')
    fd = os.open(config, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        device = check_config(config, fd)
        previous = active(config, device)
        data = contents(root)
        name = release_name(data)
        target = 'versions/' + name
        versions = config / 'versions'
        versions.mkdir(mode=0o700, exist_ok=True)
        private(versions, True, device)
        stage(versions, name, data, device)
        if previous and previous[0] == target:
            return target
        check_config(config, fd)
        link = config / 'live'
        if previous is None:
            link.symlink_to(target)  # Exclusive creation, including for dangling links.
        else:
            tmp = config / ('.live-' + secrets.token_hex(12))
            tmp.symlink_to(target)
            marker = tmp.lstat()
            try:
                require(active(config, device) == previous, FOREIGN)
                os.replace(tmp, link)
            finally:
                if os.path.lexists(tmp) and os.path.samestat(marker, tmp.lstat()):
                    tmp.unlink()
        return target
    finally:
        os.close(fd)


def main(root=ROOT):
    try:
        print(f'ArrPorter-Hooks bereit unter config/live ({publish(root)}). Nur als Dienstbenutzer ausführen.')
        return 0
    except Skip as exc:
        print(f'WARNUNG: Hook-Update übersprungen. {exc}')
    except (OSError, UnicodeError, RuntimeError) as exc:
        print(f'WARNUNG: Hook-Update übersprungen ({type(exc).__name__}). '
              'Konfiguration, Berechtigungen und verfügbaren Speicher prüfen.')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())

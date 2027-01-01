"""Edit just the literal pack-recovery setting in an owner-controlled shared file."""
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time

from pack_recovery import MODES


def config_root(root):
    """Allow the documented checkout link and the active Docker hook snapshot."""
    shared = root / 'arrporter.conf'
    config = root / 'config'
    if shared.is_symlink() and os.readlink(shared) == 'config/arrporter.conf' and config.resolve() == config:
        return config
    if (root.parent.name == 'versions' and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-[a-f0-9]{16}', root.name)
            and root.resolve() == root and shared.is_symlink() and os.readlink(shared) == '../../arrporter.conf'):
        live = root.parent.parent / 'live'
        if live.is_symlink() and os.readlink(live) == 'versions/' + root.name:
            return live.parent
    return root


def mode_file(root, instance):
    base = config_root(root)
    if instance in ('', 'sonarr'):
        return base / 'arrporter.conf'
    if not re.fullmatch(r'sonarr-[a-z0-9][a-z0-9-]{0,39}', instance):
        raise ValueError('Ungültige Sonarr-Instanz.')
    return base / 'instances' / instance / 'settings.conf'


CONF = mode_file(Path(__file__).resolve().parents[1], os.environ.get('ARRPORTER_INSTANCE', ''))
ASSIGNMENT = re.compile(
    r'''^([ \t]*(?:export[ \t]+)?SONARR_PACK_RECOVERY=)(["']?)(off|manual|auto)\2([ \t]*(?:#.*)?)$''', re.M)


def backup(path, data):
    """Keep the original settings private and never replace a previous backup."""
    directory = path.parent / '.backups'
    if path.absolute() != path.resolve() or directory.is_symlink():
        raise ValueError('Konfiguration oder Sicherungsverzeichnis wird umgeleitet.')
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('Sicherungsverzeichnis braucht Dienstbenutzer und Modus 0700.')
        name = f'{path.name}.{time.time_ns()}-{secrets.token_hex(4)}.bak'
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o600, dir_fd=fd), 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot(config):
    if config.get('UPPOLLO_CONFIG') or CONF.resolve() != CONF or not CONF.is_file():
        raise ValueError('Nur eine reguläre Konfigurationsdatei kann bearbeitet werden.')
    meta = CONF.stat()
    if (meta.st_nlink != 1 or meta.st_uid != os.geteuid() or not os.access(CONF, os.W_OK)
            or not os.access(CONF.parent, os.W_OK | os.X_OK)):
        raise ValueError('Modus in der Konfigurationsdatei ändern. Diese Datei ist hier nur lesbar.')
    text = CONF.read_bytes().decode('utf-8')
    matches = list(ASSIGNMENT.finditer(text))
    assignments = [line for line in text.splitlines() if not line.lstrip().startswith('#')
                   and 'SONARR_PACK_RECOVERY' in re.sub('SONARR_PACK_RECOVERY_DELAY', '', line)]
    if (len(matches) != len(assignments) or len(matches) > 1 or '\r' in text or
            (matches[0][3] if matches else 'manual') != config.get('SONARR_PACK_RECOVERY', 'manual')):
        raise ValueError('Dynamischer, mehrfacher oder geänderter Eintrag. Bitte Konfiguration prüfen.')
    return meta, text, matches


def editable(config):
    try:
        snapshot(config)
    except (ValueError, OSError, AttributeError):
        return False
    return True


def set_mode(config, mode):
    if mode not in MODES:
        raise ValueError('Zulässig sind off, manual und auto.')
    import fcntl
    with CONF.open('rb') as current:
        fcntl.flock(current, fcntl.LOCK_EX)
        meta, text, matches = snapshot(config)
        if not os.path.samestat(meta, os.fstat(current.fileno())):
            raise ValueError('Konfiguration inzwischen geändert. Bitte neu laden.')
        if matches:
            match = matches[0]
            updated = text[:match.start(3)] + mode + text[match.end(3):]
        else:
            updated = text + ('' if text.endswith('\n') else '\n') + 'SONARR_PACK_RECOVERY=' + mode + '\n'
        if updated == text:
            return
        backup(CONF, text.encode('utf-8'))
        fd, name = tempfile.mkstemp(dir=CONF.parent, prefix='.arrporter-', suffix='.conf')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(updated.encode('utf-8'))
                stream.flush()
                if os.fstat(fd).st_gid != meta.st_gid:
                    os.fchown(fd, -1, meta.st_gid)
                os.fchmod(fd, stat.S_IMODE(meta.st_mode) & 0o777)
                os.fsync(fd)
            if not os.path.samestat(CONF.stat(), meta) or CONF.read_bytes() != text.encode('utf-8'):
                raise ValueError('Konfiguration inzwischen geändert. Bitte neu laden.')
            os.replace(name, CONF)
        finally:
            Path(name).unlink(missing_ok=True)

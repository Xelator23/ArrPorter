"""UI source labels. Never change importer decisions or rewrite stored job metadata."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
import unicodedata

from recovery_mode import config_root
import ui_activity


GROUPS = {'torrent': 'Torrent', 'usenet': 'Usenet', 'blackhole': 'Blackhole', 'unknown': 'Sonstige'}
DEFAULTS = [dict(kind='group', match=key, name=name) for key, name in GROUPS.items()]
GROUP_FOR_SOURCE = {name: key for key, name in ui_activity.SOURCES.items()}
MAX_BYTES = 32768
READONLY = 'Quellen sind nur lesbar. Bitte die Rechte im Konfigurationsordner prüfen.'
STALE = 'Die Quellen wurden inzwischen geändert. Bitte die Ansicht neu laden.'


class SourceError(ValueError):
    """Only these messages are safe to display."""


def key(text):
    return unicodedata.normalize('NFC', text.strip()).casefold()


def validate(items):
    if not isinstance(items, list) or len(items) > 32:
        raise SourceError('Maximal 32 Quellen möglich.')
    seen_names, seen_matches = {key('Ohne Zuordnung')}, set()
    for item in items:
        if (not isinstance(item, dict) or set(item) != {'kind', 'match', 'name'}
                or not all(isinstance(v, str) for v in item.values())):
            raise SourceError('Ungültige Quelle.')
        name, kind, match = item['name'], item['kind'], item['match']
        if (name.strip() != name or not 1 <= len(name) <= 48 or not name.isprintable()
                or any(c in name for c in ('<', '>', '://'))):
            raise SourceError('Bitte einen Anzeigenamen mit 1 bis 48 Zeichen eingeben.')
        if key(name) in seen_names:
            raise SourceError('Dieser Anzeigename ist bereits vergeben oder reserviert.')
        if kind == 'group':
            if match not in GROUPS:
                raise SourceError('Unbekannte Quellengruppe.')
        elif kind not in ('client', 'type') or not match or ui_activity.client_text(match) != match:
            raise SourceError('Bitte einen gültigen Clientnamen oder Typ mit maximal 80 Zeichen angeben.')
        identity = kind, key(match)
        if identity in seen_matches:
            raise SourceError('Diese Zuordnung ist bereits vergeben. Bearbeite die vorhandene Quelle.')
        seen_names.add(key(name))
        seen_matches.add(identity)
    return items


def assign(jobs, items):
    """A specific download client wins over its type, then the importer's source family."""
    lookup = {(item['kind'], key(item['match'])): i for i, item in enumerate(items)}
    for job in jobs:
        client = key(job.get('client') or '')
        kind = key(job.get('clientType') or '')
        group = GROUP_FOR_SOURCE.get(job.get('source'), 'unknown')
        pairs = (('client', client), ('type', kind), ('group', group))
        job['sourceIndex'] = next((lookup[p] for p in pairs if p in lookup), -1)
        job.pop('sourceViaType', None)
        # Older logs often only identify the application. Never guess a Blackhole's
        # client or override an explicit type/group rule or a different instance name.
        if (job['sourceIndex'] == -1 and not client and kind in ('qbittorrent', 'sabnzbd', 'nzbget')
                and ui_activity.CLIENTS[kind] == job.get('source') and ('client', kind) in lookup):
            job['sourceIndex'] = lookup['client', kind]
            job['sourceViaType'] = True


def _snapshot(directory, *, copy=None):
    if not directory.is_dir() or directory.resolve() != directory:
        raise SourceError(READONLY)
    path = directory / 'sources.json'
    editable = os.name == 'posix' and os.access(directory, os.W_OK | os.X_OK)
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return DEFAULTS, 'new', editable
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > MAX_BYTES:
        raise SourceError(READONLY)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        if not os.path.samestat(meta, os.fstat(stream.fileno())):
            raise SourceError(STALE)
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise SourceError(READONLY)
    settings = json.loads(raw.decode('utf-8'))
    if (not isinstance(settings, dict) or set(settings) != {'schema', 'items'}
            or type(settings['schema']) is not int or settings['schema'] != 1):
        raise SourceError(READONLY)
    editable = editable and meta.st_uid == os.geteuid() and bool(meta.st_mode & 0o200) and os.access(path, os.W_OK)
    result = validate(settings['items']), sha256(raw).hexdigest(), editable
    if copy is not None:
        copy.append(raw)
    return result


def read_sources(root):
    try:
        items, version, editable = _snapshot(config_root(root))
        return dict(items=items, defaults=DEFAULTS, version=version, editable=editable,
                    message='' if editable else READONLY)
    except (OSError, RuntimeError, ValueError):
        return dict(items=DEFAULTS, defaults=DEFAULTS, version='', editable=False,
                    message='Quellenliste nicht lesbar. Bitte sources.json prüfen. Es gelten die Standardquellen.')


def save_sources(root, version, items):
    validate(items)
    if os.name != 'posix':
        raise SourceError(READONLY)
    import fcntl
    try:
        directory = config_root(root)
        path = directory / 'sources.json'
        # Hold the same directory lock as prepare-ui.sh, including on first creation.
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            def check(copy=None):
                if config_root(root) != directory or not os.path.samestat(os.fstat(fd), directory.stat()):
                    raise SourceError(STALE)
                _, current, editable = _snapshot(directory, copy=copy)
                if not editable:
                    raise SourceError(READONLY)
                if version != current:
                    raise SourceError(STALE)
            original = []
            check(original)
            raw = (json.dumps(dict(schema=1, items=items), ensure_ascii=False, indent=2) + '\n').encode()
            if len(raw) > MAX_BYTES:
                raise SourceError('Die Quellenliste ist zu groß.')
            tmp, name = tempfile.mkstemp(dir=directory, prefix='.arrporter-sources-', suffix='.tmp')
            try:
                with os.fdopen(tmp, 'wb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                if original:
                    from recovery_mode import backup
                    backup(path, original[0])
                check()
                os.replace(name, path)
            finally:
                Path(name).unlink(missing_ok=True)
        finally:
            os.close(fd)
    except SourceError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise SourceError('Quellen konnten nicht gespeichert werden. Bitte Dateirechte und sources.json prüfen.') from None
    return {'message': 'Quellen gespeichert.'}

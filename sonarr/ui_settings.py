"""Read and update the literal ArrPorter configuration subset used by the UI.

Never execute a Bash file here. Keep unexposed settings and comments byte-for-byte.
"""
from contextlib import contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from instance_setup import EXTRA, private_directory
from recovery_mode import backup


ROOT = Path(__file__).resolve().parents[1]
_GENERAL = dict(RADARR_DRY_RUN=True, SONARR_DRY_RUN=True, SONARR_EXTRAS_ONLY=False,
                XREL_CHECK=True, RADARR_AUTO_CLEANUP=False, SONARR_AUTO_CLEANUP=False,
                SONARR_PACK_RECOVERY_DELAY=600, CLEANUP_INTERVAL=600)
_MAPS = ('ALLOWED_RESOLUTIONS', 'ALLOWED_TAGS')
_LISTS = ('EXCLUDED_GROUPS', 'NFO_REQUIRED_GROUPS', 'EXCLUDED_INDEXERS')
_LIMIT = 512 * 1024
# A public version must not be a password verification oracle for arrporter.conf.
_SECRET = secrets.token_bytes(32)
_INVALID = 'Dynamische oder mehrdeutige Konfiguration. Bitte die Datei direkt prüfen.'
_STALE = 'Die Datei wurde geändert. Bitte neu laden.'
_READONLY = 'Nur lesbar. Dateieigentümer und Schreibrechte für Datei und Verzeichnis prüfen.'


class _Invalid(ValueError):
    """Only these messages can be sent to a browser."""


def _check(ok, message=_INVALID):
    if not ok:
        raise _Invalid(message)


def _token(name, item):
    # No shell interpolation, separators, globbing, paths or URL credentials.
    pattern = r'\w[\w .()+-]{0,127}' if name == 'EXCLUDED_INDEXERS' else r'\w[\w.+-]{0,127}'
    _check(isinstance(item, str) and item == item.strip() and re.fullmatch(pattern, item),
           'Ungültiger Filtereintrag. Namen ohne führendes Minus oder Sonderzeichen angeben.')


def _validate(key, value):
    if key in _GENERAL:
        if type(_GENERAL[key]) is bool:
            _check(type(value) is bool, 'Schalter benötigt true oder false.')
        else:
            minimum = 10 if key == 'CLEANUP_INTERVAL' else 60
            _check(type(value) is int and minimum <= value <= 86400,
                   f'Intervall muss zwischen {minimum} und 86400 Sekunden liegen.')
        return
    _check(type(value) is (dict if key in _MAPS else list) and len(value) <= 1024,
           'Ungültige Filterliste.')
    seen = set()
    for item in value:
        _token(key, item)
        _check(item.casefold() not in seen, 'Doppelter Filtereintrag.')
        seen.add(item.casefold())
        if key in _MAPS:
            _check(type(value[item]) is bool, 'Filter benötigt true oder false.')


# Recognize simple quoted literals, unquoted values and the escaped words
# written by migrate-config.sh. Non-UI fields are never decoded or exported.
_SCALAR = re.compile(
    r'''[ \t]*(?:export[ \t]+)?(\w+)=('[^']*'|"(?:[^"\\$\x60]|\\.)*"|(?:[^\s"'\\;&|<>()$\x60]|\\.)*)(?:[ \t]+#.*|[ \t]*)''')
_END = r'[ \t]*(?:#.*)?'
_START = re.compile(r'[ \t]*(?:(declare[ \t]+-[aA][ \t]+))?(\w+)(=\()?')
_PAIR = re.compile(r'''\[(["']?)([\w.+-]+)\1\]=(["']?)(true|false)\3''')
_ITEM = re.compile(r'''(["'])([\w .()+-]+)\1|([\w.+-]+)''')


def _parse(text, general):
    """Record offsets of named values only, so comments never have to be recreated."""
    values = dict(_GENERAL) if general else {**{k: {} for k in _MAPS}, **{k: [] for k in _LISTS}}
    fields = {}
    anchors = {}
    array = None
    for line in re.finditer(r'[^\n]+', text):
        s, offset = line[0], line.start()
        if re.fullmatch(_END, s):
            continue
        pos = 0
        if array is None:
            match = _SCALAR.fullmatch(s)
            if match:
                key, raw = match.groups()
                if general and key in _GENERAL:
                    literal = re.fullmatch(r'''(['"]?)(true|false|[0-9]{1,5})\1''', raw)
                    _check(key not in fields and literal)
                    word = literal[2]
                    value = int(word) if word.isdigit() else word == 'true'
                    _validate(key, value)
                    values[key] = value
                    start = offset + match.start(2) + literal.start(2)
                    fields[key] = start, start + len(word)
                elif general and key in ('RADARR_FILTER_CONFIG', 'FILTER_CONFIG') and raw not in ("''", '""', ''):
                    fields['custom_filter'] = True
                else:
                    _check(key not in _LISTS + _MAPS)
                continue
            _check(not general)
            match = _START.match(s)
            _check(match)
            declaration, key, opening = match.groups()
            _check(key in values)
            pos = match.end()
            if declaration or opening:
                _check(key not in fields)
                if key in _MAPS:
                    _check(declaration and declaration.rstrip().endswith('-A'))
                    fields[key] = {}
                else:
                    _check(opening and (not declaration or declaration.rstrip().endswith('-a')))
                    fields[key] = []
                if not opening:
                    _check(re.fullmatch(_END, s[pos:]))
                    anchors[key] = line.end()
                    continue
                array = key
            else:
                _check(key in _MAPS and key in fields)
        else:
            key = array
        while True:
            while pos < len(s) and s[pos] in ' \t':
                pos += 1
            if pos == len(s) or s[pos] == '#':
                _check(array)
                break
            if s[pos] == ')':
                _check(array and re.fullmatch(_END, s[pos+1:]))
                anchors[key] = line.end() if key in _MAPS else offset + pos
                array = None
                break
            if key in _MAPS:
                token = _PAIR.match(s, pos)
                _check(token and token[2] not in values[key])
                values[key][token[2]] = token[4] == 'true'
                start = pos if array else match.start(2)
                fields[key][token[2]] = (offset + start, offset + token.end(),
                                         offset + token.start(4), offset + token.end(4))
            else:
                token = _ITEM.match(s, pos)
                _check(token)
                values[key].append(token[2] or token[3])
                fields[key].append((offset + pos, offset + token.end()))
            pos = token.end()
            if array is None:
                _check(not s[pos:] or re.fullmatch(r'[ \t]+(?:#.*)?', s[pos:]))
                anchors[key] = line.end()
                break
            _check(pos == len(s) or s[pos] in ' \t)')
    _check(array is None)
    if not general:
        for key, value in values.items():
            _validate(key, value)
    return values, fields, anchors


def _render(text, general, changes):
    before, fields, anchors = _parse(text, general)
    _check(type(changes) is dict and changes and changes.keys() <= before.keys(),
           'Unbekannte oder fehlende Einstellung.')
    edits, append = [], []
    for key, value in changes.items():
        _validate(key, value)
        old = before[key]
        if old == value:
            continue
        if general:
            if key in fields:
                edits.append((*fields[key], str(value).lower()))
            else:
                append.append(f'{key}={str(value).lower()}')
        elif key in _MAPS:
            if key == 'ALLOWED_RESOLUTIONS':
                _check(any(value.values()), 'Mindestens eine Auflösung erlauben.')
            for label, (a, b, c, d) in fields.get(key, {}).items():
                if label not in value:
                    edits.append((a, b, ''))
                elif old[label] != value[label]:
                    edits.append((c, d, str(value[label]).lower()))
            added = [f'{key}["{k}"]="{str(v).lower()}"' for k, v in value.items() if k not in old]
            if key not in anchors:
                append.extend([f'declare -A {key}=()', *added])
            elif added:
                edits.append((anchors[key], anchors[key], '\n' + '\n'.join(added)))
        else:
            # Preserve the surrounding layout and any inline comments.
            words = [f'"{item}"' for item in value]
            if key not in fields:
                append.append(key + '=(' + ' '.join(words) + ')')
                continue
            for index, (a, b) in enumerate(fields[key]):
                if index >= len(words) or old[index] != value[index]:
                    edits.append((a, b, words[index] if index < len(words) else ''))
            extra = words[len(old):]
            if extra:
                end = anchors[key]
                chunk = ('    ' + ' '.join(extra) + '\n' if text[end-1] == '\n'
                         else ' ' + ' '.join(extra))
                edits.append((end, end, chunk))
    for start, end, change in sorted(edits, reverse=True):
        text = text[:start] + change + text[end:]
    if append:
        text += ('' if text.endswith('\n') else '\n') + '\n'.join(append) + '\n'
    _check(len(text.encode()) <= _LIMIT and _parse(text, general)[0] == {**before, **changes})
    return text


def _version(data):
    return hmac.digest(_SECRET, data, hashlib.sha256).hex()


@contextmanager
def _file(section, write=False, *, profile=False, archived=False):
    extra = isinstance(section, str) and EXTRA.fullmatch(section)
    _check(extra or section in ('general', 'radarr', 'sonarr'), 'Unbekannter Bereich.')
    _check(not os.environ.get('UPPOLLO_CONFIG'), 'Abweichende Konfiguration. Bitte direkt bearbeiten.')
    if section == 'radarr':
        with _file('general') as (_, _, data, _):
            _check(not _parse(data.decode(), True)[1].get('custom_filter') and not os.getenv('FILTER_CONFIG'),
                   'Abweichende Radarr-Filterdatei. Bitte direkt bearbeiten.')
    if extra:
        folder = ROOT / 'instances' / (('.archived-' if archived else '') + section)
        private_directory(folder.parent)
        private_directory(folder)
        path = folder / ('settings.conf' if profile else 'filters.conf')
    else:
        path = ROOT / 'arrporter.conf' if section == 'general' else ROOT / section / 'filters.conf'
    _check(path.resolve() == path and path.is_file(), 'Konfigurationsdatei fehlt oder wird umgeleitet.')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        if write:
            _check(os.name == 'posix', _READONLY)
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        meta = os.fstat(stream.fileno())
        _check(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and
               os.path.samestat(meta, path.lstat()) and path.resolve() == path, _STALE)
        data = stream.read(_LIMIT + 1)
        _check(len(data) <= _LIMIT and b'\r' not in data and b'\0' not in data, _INVALID)
        editable = bool(os.name == 'posix' and meta.st_uid == os.geteuid() and meta.st_mode & 0o200
                        and os.access(path, os.W_OK) and os.access(path.parent, os.W_OK | os.X_OK))
        _check(not write or editable, _READONLY)
        yield path, meta, data, editable


def read_settings(extra=()):
    sections = {}
    for key in ('general', 'radarr', 'sonarr', *extra):
        try:
            with _file(key) as (_, _, data, editable):
                values, _, _ = _parse(data.decode(), key == 'general')
                sections[key] = dict(editable=editable, version=_version(data), values=values,
                                     message='' if editable else _READONLY)
        except (OSError, RuntimeError, ValueError) as exc:
            message = str(exc) if isinstance(exc, _Invalid) else 'Konfigurationsdatei nicht lesbar.'
            sections[key] = dict(editable=False, version='', values={}, message=message)
    return sections


def replace_config(path, meta, original, new):
    """Replace a locked literal config only while its original bytes still match."""
    if new == original:
        return
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.arrporter-', suffix='.conf')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(new)
            stream.flush()
            if os.fstat(fd).st_gid != meta.st_gid:
                os.fchown(fd, -1, meta.st_gid)
            os.fchmod(fd, stat.S_IMODE(meta.st_mode) & 0o777)
            os.fsync(fd)
        backup(path, original)
        _check(path.resolve() == path and os.path.samestat(meta, path.lstat())
               and path.stat().st_nlink == 1 and path.read_bytes() == original, _STALE)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def save_settings(section, version, values):
    """Persist only validated literals. Share the file lock with recovery_mode.set_mode."""
    try:
        with _file(section, write=True) as (path, meta, original, _):
            _check(type(version) is str and hmac.compare_digest(_version(original), version), _STALE)
            new = _render(original.decode(), section == 'general', values).encode()
            replace_config(path, meta, original, new)
    except _Invalid:
        raise
    except (OSError, RuntimeError, ValueError, TypeError):
        raise ValueError('Speichern fehlgeschlagen. Konfiguration und Zugriffsrechte prüfen.') from None
    return {'message': 'Konfiguration gespeichert. Der nächste Aufruf verwendet die Änderung.'}

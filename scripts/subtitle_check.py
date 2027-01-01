"""Local checks when a known release lacks per-subtitle reference data."""
from collections import defaultdict
from pathlib import PurePosixPath
import re


SUBS = {'.idx', '.sub', '.srt', '.vtt', '.ass', '.ssa', '.sup'}
SUB_FILES = SUBS | {'.ifo'}
WARNING = ('srrDB WARNUNG: Untertitel nur lokal geprüft. Originalnamen und CRC32 sind '
           'nicht vollständig durch srrDB bestätigt.')


def _fail(reason):
    raise ValueError(f'srrDB: Lokale Untertitelprüfung fehlgeschlagen: {reason}.')


def _lines(stream, name):
    # A binary file may have the wrong extension and no newlines at all.
    while line := stream.readline(1024 * 1024):
        if len(line) == 1024 * 1024 or b'\0' in line:
            _fail(f'ungültige Textzeile in {name}')
        yield line.strip()


def _related(stem, base):
    """Only language and track qualifiers may follow the original basename."""
    return base and stem.startswith(base) and re.fullmatch(
        r'(?:[._ -](?:[a-z]{2,3}|german|english|deutsch|forced|full|sdh|signs|default|[0-9]+))*',
        stem[len(base):], re.I)


def subtitle_path_map(paths):
    """Canonicalize only Subs components, keeping episode, language and file names exact."""
    spellings = {}
    changes = {}
    for path in paths:
        parts = list(path.parts)
        for i, part in enumerate(parts[:-1]):
            if part.lower() != 'subs':
                continue
            parent = tuple(parts[:i])
            if spellings.setdefault(parent, part) != part:
                raise ValueError('srrDB: Mehrdeutige Schreibweise des Untertitelordners Subs.')
            parts[i] = 'Subs'
        if tuple(parts) != path.parts:
            changes[path] = PurePosixPath(*parts)
    return changes


def archive_members(archives, expected, local):
    """Admit matching paths only for an announced archive with no individual track list."""
    unlisted = set()
    for marker in sorted(archives):
        directory = marker.parent
        if any(p.suffix.lower() in SUBS and directory in p.parents for p in expected):
            continue  # An explicit list is authoritative, even if some entries lack CRCs.
        if marker.suffix.lower() == '.srr':
            _fail(f'keine Untertitel in {marker}')
        # A main-level <name>-subs archive may be unpacked in Subs/ by the hook.
        parents = {directory}
        if directory.name.lower() not in {'subs', 'subtitles', 'vobsubs'}:
            parents.add(directory / 'Subs')
        base = re.sub(r'(?:^|[._-])(?:vob)?subs?$', '', marker.stem, flags=re.I)
        if base:
            stems = {base}
        else:
            stems = {p.stem for p in expected if p.suffix.lower() in {'.mkv', '.mp4'}
                     and p.parent in (directory, directory.parent)}
        matches = {p for p in local if p.parent in parents and p.suffix.lower() in SUB_FILES
                   and p not in expected and any(_related(p.stem, stem) for stem in stems)}
        if not any(p.suffix.lower() in SUBS for p in matches):
            raise ValueError(f'srrDB: Untertitel unter {directory} angekündigt, lokal fehlen passende Untertitel.')
        unlisted.update(matches)
    return unlisted


def _check_vobsub(name, idx, sub):
    """Read each IDX reference against its SUB without extracting any subtitle text."""
    size = sub.stat().st_size
    if size == 0 or size % 2048:
        _fail(f'SUB-Datei leer oder unvollständig für {name}')
    count = 0
    with idx.open('rb') as index, sub.open('rb') as packets:
        for raw in _lines(index, name):
            line = raw.lower()
            if not line or line.startswith(b'#'):
                continue
            if not line.startswith(b'timestamp') and b'filepos' not in line:
                continue
            match = re.fullmatch(rb'timestamp:\s*\d+:[0-5]\d:[0-5]\d:\d{3},\s*filepos:\s*([0-9a-f]{1,16})', line)
            if not match:
                _fail(f'ungültiger IDX-Eintrag in {name}')
            offset = int(match[1], 16)
            if offset % 2048 or offset >= size:
                _fail(f'ungültige SUB-Position in {name}')
            packets.seek(offset)
            packet = packets.read(2048)
            if (len(packet) != 2048 or not packet.startswith(b'\0\0\1\xba')
                    or b'\0\0\1\xbd' not in packet):
                _fail(f'IDX-Verweis ohne passendes SUB-Paket in {name}')
            count += 1
    if not count:
        _fail(f'keine IDX-Verweise in {name}')


def _check_pgs(name, source):
    # PGS segments carry a 13-byte header followed by the declared payload.
    seen_object = False
    last_type = None
    with source.open('rb') as stream:
        while header := stream.read(13):
            if len(header) != 13 or header[:2] != b'PG':
                _fail(f'ungültiger SUP-Abschnitt in {name}')
            size = int.from_bytes(header[11:13], 'big')
            if len(stream.read(size)) != size:
                _fail(f'unvollständige SUP-Datei {name}')
            last_type = header[10]
            seen_object |= last_type == 0x15 and size > 0
    if not seen_object or last_type != 0x80:
        _fail(f'keine abgeschlossene PGS-Spur in {name}')


def _check_text(name, source):
    ext = name.suffix.lower()
    stamp = rb'(?:\d+:)?[0-5]\d:[0-5]\d[.,]\d{3}'
    seen = pending = False
    with source.open('rb') as stream:
        lines = _lines(stream, name)
        if ext == '.vtt' and not next(lines, b'').removeprefix(b'\xef\xbb\xbf').startswith(b'WEBVTT'):
            _fail(f'ungültiger WebVTT-Kopf in {name}')
        for line in lines:
            if ext in {'.ssa', '.ass'}:
                if line.lower().startswith(b'dialogue:') and line.count(b',') >= 9 and line.split(b',', 9)[9].strip():
                    seen = True
            elif b'-->' in line:
                if pending or not re.fullmatch(stamp + rb'\s*-->\s*' + stamp + rb'(?:\s+.*)?', line):
                    _fail(f'ungültige Zeitangabe in {name}')
                pending = True
            elif pending:
                if not line:
                    _fail(f'leerer Untertiteleintrag in {name}')
                seen, pending = True, False
    if pending or not seen:
        _fail(f'keine vollständige Textspur in {name}')


def validate_subtitles(sources, local_only):
    """Group by transit paths, since Sonarr stores each source as a separate .extra file."""
    groups = defaultdict(dict)
    for name in sources:
        ext = name.suffix.lower()
        if ext not in SUB_FILES:
            continue
        tracks = groups[name.with_suffix('')]
        if ext in tracks:
            _fail(f'mehrdeutige Zuordnung für {name}')
        tracks[ext] = name
    for stem, tracks in groups.items():
        if ('.idx' in tracks) != ('.sub' in tracks):
            missing = '.sub' if '.idx' in tracks else '.idx'
            _fail(f'fehlender Partner {stem}{missing}')
        if not local_only.intersection(tracks.values()):
            continue
        if any(part.startswith('.') for part in stem.parts):
            _fail(f'ungültiger Pfad für {stem}')
        if '.idx' in tracks and (tracks['.idx'] in local_only or tracks['.sub'] in local_only):
            _check_vobsub(tracks['.idx'], sources[tracks['.idx']], sources[tracks['.sub']])
        for ext, name in tracks.items():
            if name not in local_only or ext in {'.idx', '.sub'}:
                continue
            if ext == '.ifo':
                with sources[name].open('rb') as stream:
                    if not (tracks.keys() & SUBS) or stream.read(12) not in (b'DVDVIDEO-VTS', b'DVDVIDEO-VMG'):
                        _fail(f'ungültige IFO oder zugehörige Spur fehlt für {name}')
            elif ext == '.sup':
                _check_pgs(name, sources[name])
            else:
                _check_text(name, sources[name])

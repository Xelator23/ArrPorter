"""Verify a transit inventory and retrieve original NFO bytes for CRC mismatches."""
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, build_opener
import zlib


VIDEOS = {'.mkv', '.mp4'}
SUBS = {'.idx', '.sub', '.srt', '.vtt', '.ass', '.ssa', '.sup'}
MEDIA = VIDEOS | SUBS | {'.nfo'}
LIMIT = 4 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    timeouts = (15, 30)
    for attempt, timeout in enumerate(timeouts, start=1):
        try:
            with build_opener(NoRedirect()).open(url, timeout=timeout) as response:
                data = response.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise ValueError('srrDB: Metadaten überschreiten das Größenlimit.')
            return data
        except (OSError, http.client.HTTPException) as error:
            cause = error.reason if isinstance(error, URLError) else error
            if isinstance(cause, TimeoutError) and attempt < len(timeouts):
                print(f'srrDB: Zeitüberschreitung beim Abruf von {url}. Neuer Versuch in 2 Sekunden.',
                      file=sys.stderr, flush=True)
                time.sleep(2)
                continue
            raise ValueError(f'srrDB: Abruf von {url} fehlgeschlagen (Versuch {attempt}/{len(timeouts)}): {error}.') from None


def relative(name):
    if not isinstance(name, str):
        raise ValueError('srrDB: Dateiname fehlt.')
    name = name.replace('\\', '/')
    if (any(x in {'', '.', '..'} for x in name.split('/'))
            or not name.isprintable() or ':' in name):
        raise ValueError('srrDB: Ungültiger Referenzpfad.')
    return PurePosixPath(name)


def record_crc(entries, path, crc):
    previous = entries.get(path)
    if previous is not None and crc is not None and previous != crc:
        raise ValueError(f'srrDB: Widersprüchliche CRC32 für {path}.')
    entries[path] = previous if crc is None else crc


def api_crc(row, path):
    value = row.get('crc')
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{8}', value):
        raise ValueError(f'srrDB: Ungültige CRC32 für {path}.')
    return int(value, 16)


def file_crc(path):
    checksum = 0
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            checksum = zlib.crc32(chunk, checksum)
    return checksum


def usable_nfo(data):
    text = data.decode('utf-8', errors='replace')
    media_dump = (re.search(r'^(General|Allgemein)\s*$', text, re.M | re.I)
                  and re.search(r'^[A-Za-z ]+ {10,}:', text, re.M)
                  and not re.search(r'imdb\.com|themoviedb\.org|director|handlung', text, re.I))
    return bool(text.strip()) and not media_dump


def store_nfo(path, data):
    """Publish verified bytes at a staging path without modifying existing hardlinks."""
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        temp.chmod(0o644)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def subs_members(data):
    """Read SRR stored-file and RAR4 file headers. No extraction or decompression."""
    if not data.startswith(b'\x69\x69\x69'):
        raise ValueError('srrDB: Ungültige Subs-SRR.')
    offset = 0
    members = {}
    recovery_removed = False
    while offset < len(data):
        if offset + 7 > len(data):
            raise ValueError('srrDB: Abgeschnittener SRR-Block.')
        _, kind, flags, length = struct.unpack_from('<HBHH', data, offset)
        if length < 7 or offset + length > len(data):
            raise ValueError('srrDB: Ungültige SRR-Blocklänge.')
        header = data[offset:offset + length]
        offset += length
        if kind == 0x6A:  # Embedded metadata has a body, unlike archived RAR files.
            if length < 13:
                raise ValueError('srrDB: Ungültiger SRR-Dateiblock.')
            size, name_length = struct.unpack_from('<IH', header, 7)
            if name_length == 0 or 13 + name_length > length:
                raise ValueError('srrDB: Ungültiger gespeicherter Dateiname.')
            path = relative(header[13:13 + name_length].decode('utf-8'))
            end = offset + size
            if end > len(data):
                raise ValueError('srrDB: Unvollständige SRR-Datei.')
            if path.suffix.lower() in SUBS:
                record_crc(members, path, zlib.crc32(memoryview(data)[offset:end]))
            offset = end
        elif kind == 0x71:  # Each SRR volume declares whether recovery data was stripped.
            if length < 9 or not 0 < int.from_bytes(header[7:9], 'little') <= length - 9:
                raise ValueError('srrDB: Ungültiger SRR-Volumenkopf.')
            recovery_removed = bool(flags & 0x0001)
        elif kind in {0x74, 0x7A}:  # Packed file and NEWSUB share the RAR4 file header.
            if length < 32 or flags & 0x0200:
                raise ValueError('srrDB: Unlesbarer oder nicht unterstützter RAR-Dateiname.')
            large = flags & 0x0100
            start = 40 if large else 32
            end = start + int.from_bytes(header[26:28], 'little')
            if end <= start or end > length:
                raise ValueError('srrDB: Unvollständiger RAR-Dateiname.')
            name = header[start:end]
            if kind == 0x7A:
                # NEWSUB is metadata, never a subtitle. Only stripped RR lacks its
                # advertised body. Other records (e.g. CMT) can omit LONG_BLOCK.
                if name == b'RR' and recovery_removed:
                    continue
                packed = int.from_bytes(header[7:11], 'little')
                if large:
                    packed |= int.from_bytes(header[32:36], 'little') << 32
                if packed > len(data) - offset:
                    raise ValueError('srrDB: Unvollständige RAR-Metadaten in der Subs-SRR.')
                offset += packed
                continue
            path = relative(name.decode('utf-8'))
            if path.suffix.lower() in SUBS:
                # Only the last volume carries the CRC of the full unpacked file.
                crc = None if flags & 0x0002 else int.from_bytes(header[16:20], 'little')
                record_crc(members, path, crc)
        elif kind == 0x7B:
            recovery_removed = False
        elif kind not in {0x69, 0x72, 0x73}:
            raise ValueError(f'srrDB: Unbekannter Block in der Subs-SRR ({kind:#x}).')
    if not members:
        raise ValueError('srrDB: Subs-SRR ohne lesbare Untertitelliste.')
    return members


def reference(release, read):
    part = quote(release, safe='')
    try:
        details = json.loads(read('https://api.srrdb.com/v1/details/' + part))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError('srrDB: Ungültige API-Antwort. Keine Übergabe an upPollo.') from error
    if details == []:
        return None
    if not isinstance(details, dict) or not isinstance(details.get('name'), str):
        raise ValueError('srrDB: Unerwartete Antwort auf die Release-Abfrage.')
    if details['name'] != release:
        raise ValueError(f'srrDB: Release-Name erwartet {details["name"]!r}, geplant {release!r}.')
    expected = {}
    sub_dirs = set()
    for key in ('files', 'archived-files'):
        rows = details.get(key)
        if not isinstance(rows, list):
            raise ValueError(f'srrDB: Dateiliste {key} fehlt.')
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('srrDB: Ungültiger Dateieintrag.')
            path = relative(row.get('name'))
            if any(x.lower() in {'sample', 'proof'} for x in path.parts[:-1]):
                continue
            suffix = path.suffix.lower()
            subtitle_area = (any(x.lower() in {'subs', 'subtitles', 'vobsubs'} for x in path.parts[:-1])
                             or re.search(r'[._-](?:vob)?subs?\.(?:srr|sfv|rar)$', path.name, re.I))
            if subtitle_area and suffix in {'.sfv', '.srr', '.rar'}:
                sub_dirs.add(path.parent)
            if suffix not in MEDIA and not (subtitle_area and suffix == '.srr'):
                continue
            crc = api_crc(row, path)
            if suffix == '.srr':
                data = read(f'https://www.srrdb.com/download/file/{part}/{quote(str(path))}')
                if zlib.crc32(data) != crc:
                    raise ValueError(f'srrDB: CRC32 der Metadaten fehlt oder stimmt nicht für {path}.')
                for member, member_crc in subs_members(data).items():
                    record_crc(expected, path.parent / member, member_crc)
            else:
                record_crc(expected, path, crc)
    for directory in sub_dirs:
        if not any(p.suffix.lower() in SUBS and directory in p.parents for p in expected):
            raise ValueError(f'srrDB: Untertitel unter {directory} angekündigt, Originalnamen nicht belegbar.')
    if not any(p.suffix.lower() in VIDEOS for p in expected):
        raise ValueError('srrDB: Keine prüfbare Videodatei im Release-Eintrag.')
    return expected


def check(release, folder, files, read=None, *, direct_candidate=False, mkv_plan=None):
    """Same validation as check_release for callers that don't need the lookup status."""
    report, replacements, _ = check_release(release, folder, files, read, direct_candidate=direct_candidate,
                                            mkv_plan=mkv_plan)
    return report, replacements


def _resolve_mkv_case(actual, expected, mkv_plan, direct):
    """Only override xREL proposals, never infer paths or rename extras."""
    overrides = {}
    for original, proposed in mkv_plan.items():
        old, new = relative(original), relative(proposed)
        if (old.parent != new.parent or new.suffix.lower() != '.mkv'
                or old.name.lower() != new.name.lower()):
            raise ValueError(f'srrDB: Ungültiger MKV-Namensvorschlag: {proposed}.')
        path = PurePosixPath(new.name) if direct else new
        if path not in actual:
            raise ValueError(f'srrDB: MKV fehlt im Plan: {proposed}.')
        matches = [p for p in expected if p.parent == path.parent and p.name.lower() == path.name.lower()]
        if len(matches) > 1:
            raise ValueError(f'srrDB: Mehrdeutige MKV-Schreibweise: {path}.')
        if not matches or matches[0] == path:
            continue
        target = matches[0]
        if target in actual or any(target in p.parents or p in target.parents for p in actual):
            raise ValueError(f'srrDB: Namenskollision bei MKV-Korrektur: {target}.')
        actual[target] = actual.pop(path)
        overrides[original] = str(new.with_name(target.name))
    return overrides


def check_release(release, folder, files, read=None, *, direct_candidate=False, mkv_plan=None):
    """Validate projected paths and CRCs, then finalize the original → transit MKV plan in place."""
    read = read or fetch
    expected = reference(release, read)
    if expected is None:
        return f'srrDB: Kein Eintrag für {release}. Übergabe mit lokalen Prüfungen.', {}, False
    actual = {relative(name): Path(source) for name, source in files.items()}
    direct = direct_candidate and not any(path.suffix.lower() == '.nfo' for path in expected)
    if direct:
        folder = None
        actual = {PurePosixPath(path.name): source for path, source in actual.items()}
    overrides = _resolve_mkv_case(actual, expected, mkv_plan or {}, direct)
    problems = []
    requested_nfos = {}
    if folder is not None and folder != release:
        problems.append(f'Release-Ordner erwartet {release!r}, geplant {folder!r}')
    for path in sorted(expected.keys() - actual.keys()):
        if path.suffix.lower() != '.nfo':
            problems.append(f'fehlt: {path}')
        elif expected[path] is None:
            problems.append(f'CRC32-Referenz fehlt: {path}')
        elif any(p.startswith('.') for p in path.parts) or any(p in expected for p in path.parents) or any(path in p.parents for p in expected):
            problems.append(f'Unsicherer oder kollidierender NFO-Pfad: {path}')
        else:
            requested_nfos[path] = None
    for path in sorted(actual.keys() - expected.keys()):
        problems.append(f'unerwarteter Name/Pfad: {path}')
    for path in sorted(expected.keys() & actual.keys()):
        if expected[path] is None:
            problems.append(f'CRC32-Referenz fehlt: {path}')
            continue
        checksum = file_crc(actual[path])
        if checksum != expected[path]:
            if path.suffix.lower() == '.nfo':
                requested_nfos[path] = checksum
            else:
                problems.append(f'CRC32 weicht ab: {path} (srrDB {expected[path]:08X}, lokal {checksum:08X})')
    if problems:
        raise ValueError('srrDB: ' + '; '.join(problems) + '. Keine Übergabe an upPollo.')
    replacements = {}
    messages = [f'srrDB: MKV-Schreibweise hat Vorrang vor xREL: "{mkv_plan[old]}" -> "{name}".'
                for old, name in overrides.items()]
    for path, local_crc in requested_nfos.items():
        url = f'https://www.srrdb.com/download/file/{quote(release, safe="")}/{quote(path.as_posix())}'
        try:
            data = read(url)
        except (OSError, ValueError) as error:
            raise ValueError(f'srrDB: Original-NFO {path} nicht abrufbar: {error}. Keine Übergabe an upPollo.') from error
        crc = zlib.crc32(data)
        if crc != expected[path]:
            raise ValueError(f'srrDB: CRC32 der geladenen NFO weicht ab: {path} '
                             f'(srrDB {expected[path]:08X}, Download {crc:08X}). Keine Übergabe an upPollo.')
        replacements[path.as_posix()] = data
        local = 'lokal fehlend' if local_crc is None else f'lokal {local_crc:08X}'
        messages.append(f'srrDB: Original-NFO geladen und geprüft: {path} ({local}, Original {crc:08X}).')
    if overrides:
        mkv_plan.update(overrides)
    messages.append(f'srrDB OK: {release}, {len(expected)} Dateinamen, Pfade und CRC32-Prüfsummen stimmen überein.')
    return '\n'.join(messages), replacements, True

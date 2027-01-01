"""Verify transit names and CRC32 values and retrieve original NFO bytes when needed."""
from collections import defaultdict
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote
from urllib.request import HTTPRedirectHandler, build_opener
import zlib

from subtitle_check import (SUB_FILES, WARNING as SUBTITLE_WARNING, archive_members,
                            subtitle_path_map, validate_subtitles)


VIDEOS = {'.mkv', '.mp4'}
MEDIA = VIDEOS | SUB_FILES | {'.nfo'}
LIMIT = 4 * 1024 * 1024
API = 'https://api.srrdb.com'
DETAILS = '/v1/details/'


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
            if isinstance(error, HTTPError) and error.code == 302 and url.startswith(API + DETAILS):
                # Only the release lookup can validate the spelling against the original request.
                raise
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
            if path.suffix.lower() in SUB_FILES:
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
            if path.suffix.lower() in SUB_FILES:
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


def _details(release, read):
    """Allow one spelling correction. Never open an arbitrary Location URL."""
    part = quote(release, safe='')
    for redirected in (False, True):
        try:
            details = json.loads(read(API + DETAILS + part))
        except HTTPError as error:
            with error:
                location = (error.headers or {}).get('Location', '').removeprefix(API)
                target = location.removeprefix(DETAILS)
                if (error.code != 302 or redirected or not location.startswith(DETAILS)
                        or not target.isascii() or target.lower() != part.lower()
                        or unquote(target) == release):
                    raise ValueError(f'srrDB: Abruf fehlgeschlagen (HTTP {error.code}).') from None
                part = target
                continue
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ValueError('srrDB: Ungültige API-Antwort. Keine Übergabe an upPollo.') from error
        if details == [] and not redirected:
            return None
        if not isinstance(details, dict) or not isinstance(details.get('name'), str):
            raise ValueError('srrDB: Unerwartete Antwort auf die Release-Abfrage.')
        # A redirect must lead to the exact record promised. A direct 200
        # can itself supply the canonical spelling of the requested name.
        if (details['name'] != unquote(part)
                and (redirected or quote(details['name'], safe='').lower() != part.lower())):
            raise ValueError(f'srrDB: Release-Name erwartet {details["name"]!r}, geplant {unquote(part)!r}.')
        return details


def reference(release, read, *, ignored_samples=None):
    details = _details(release, read)
    if details is None:
        return None
    part = quote(details['name'], safe='')
    expected = {}
    archives = set()
    for key in ('files', 'archived-files'):
        rows = details.get(key)
        if not isinstance(rows, list):
            raise ValueError(f'srrDB: Dateiliste {key} fehlt.')
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('srrDB: Ungültiger Dateieintrag.')
            path = relative(row.get('name'))
            if any(x.lower() in {'sample', 'samples', 'proof'} for x in path.parts[:-1]):
                continue
            suffix = path.suffix.lower()
            # Some releases list the preview beside the feature, outside Sample/.
            # Exclude it before CRC matching, never by a substring of the title.
            if suffix in VIDEOS and re.search(r'(?:^|[._ -])sample$', path.stem, re.I):
                if ignored_samples is not None:
                    ignored_samples.add(path)
                continue
            subtitle_area = (any(x.lower() in {'subs', 'subtitles', 'vobsubs'} for x in path.parts[:-1])
                             or re.search(r'[._-](?:vob)?subs?\.(?:srr|sfv|rar)$', path.name, re.I))
            if subtitle_area and suffix in {'.sfv', '.srr', '.rar'}:
                archives.add(path)
            if suffix not in MEDIA and not (subtitle_area and suffix == '.srr'):
                continue
            crc = api_crc(row, path)
            if suffix == '.srr':
                data = read(f'https://www.srrdb.com/download/file/{part}/{quote(str(path))}')
                if zlib.crc32(data) != crc:
                    raise ValueError(f'srrDB: CRC32 der Metadaten fehlt oder stimmt nicht für {path}.')
                for member, member_crc in subs_members(data).items():
                    if member_crc is None:
                        raise ValueError(f'srrDB: Unvollständige Archivfolge in {path} für {member}.')
                    record_crc(expected, path.parent / member, member_crc)
            else:
                record_crc(expected, path, crc)
    if not any(p.suffix.lower() in VIDEOS for p in expected):
        raise ValueError('srrDB: Keine prüfbare Videodatei im Release-Eintrag.')
    # Fetch SRR files at their exact remote URLs. Only normalize the paths
    # used for matching the extracted subtitles and their archive markers.
    names = subtitle_path_map(archives | {p for p in expected if p.suffix.lower() in SUB_FILES})
    return ({names.get(p, p): crc for p, crc in expected.items()},
            {names.get(p, p) for p in archives}, details['name'])


def check(release, folder, files, read=None, *, direct_candidate=False, mkv_plan=None, enabled='true',
          nfo_duplicates=None, transit_plan=None):
    """Same validation as check_release for callers that don't need the lookup status."""
    report, replacements, _ = check_release(release, folder, files, read, direct_candidate=direct_candidate,
                                            mkv_plan=mkv_plan, enabled=enabled, nfo_duplicates=nfo_duplicates,
                                            transit_plan=transit_plan)
    return report, replacements


def _crc_index(checksums):
    index = defaultdict(list)
    for path, crc in checksums.items():
        if crc is not None:
            index[path.parent, path.suffix.lower(), crc].append(path)
    return index


def _match_names(local, expected):
    """Reserve exact paths. Only pair unique CRCs within the same directory and file type."""
    extra = local.keys() - expected.keys()
    missing = expected.keys() - local.keys()
    if not extra or not missing:
        return {}
    sources, targets = _crc_index(local), _crc_index(expected)
    matched = {}
    for path in sorted(extra):
        key = path.parent, path.suffix.lower(), local[path]
        candidates = targets.get(key, [])
        if not candidates:
            continue
        if len(candidates) != 1 or len(sources[key]) != 1 or candidates[0] not in missing:
            raise ValueError(f'srrDB: Mehrdeutige CRC32-Zuordnung für {path} ({local[path]:08X}).')
        matched[path] = candidates[0]

    # This pair still has to pass the NFO download and CRC check before publication.
    def nfos_by_folder(paths):
        groups = defaultdict(list)
        for path in paths:
            if path.suffix.lower() == '.nfo':
                groups[path.parent].append(path)
        return groups

    remaining = nfos_by_folder(missing - set(matched.values()))
    for folder, paths in nfos_by_folder(extra - matched.keys()).items():
        if folder in remaining:
            if len(paths) != 1 or len(remaining[folder]) != 1:
                raise ValueError(f'srrDB: Mehrdeutige NFO-Zuordnung unter {folder}.')
            matched[paths[0]] = remaining[folder][0]
    return matched


def _duplicate_nfos(actual, expected):
    """Only collapse a single unambiguous srrDB target, never a set of episode NFOs."""
    names = sorted(p for p in actual if p.suffix.lower() == '.nfo')
    targets = [p for p in expected if p.suffix.lower() == '.nfo']
    if len(names) < 2 or len(targets) != 1:
        return {}, None
    target, = targets
    if any(p.parent != target.parent for p in names):
        raise ValueError('srrDB: NFO-Dateien in unterschiedlichen Ordnern.')
    if expected[target] is None:
        raise ValueError(f'srrDB: CRC32-Referenz fehlt: {target}. Keine Übergabe an upPollo.')
    # A numbered copy can be the only original, even when the expected
    # filename already exists. Inspect every candidate before choosing one.
    match = None
    for path in names:
        source = actual[path]
        if not source.is_file() or source.is_symlink() or source.resolve() != source:
            raise ValueError('srrDB: Unsichere lokale NFO-Datei.')
        with source.open('rb') as stream:
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError('srrDB: Lokale NFO überschreitet das Größenlimit.')
        if zlib.crc32(data) != expected[target]:
            continue
        if match is not None and data != match[1]:
            raise ValueError('srrDB: Unterschiedliche NFO-Inhalte mit derselben Referenz-CRC32.')
        if match is None or path == target:
            match = (path, data)
    return {target.as_posix(): tuple(p.as_posix() for p in names)}, match


def check_release(release, folder, files, read=None, *, direct_candidate=False, mkv_plan=None, enabled='true',
                  nfo_duplicates=None, transit_plan=None):
    """Publish names and duplicate plans only after every check succeeds."""
    if enabled == 'false':
        return 'srrDB: Abgleich deaktiviert. Weiter mit lokalen Prüfungen.', {}, False
    if enabled != 'true':
        raise ValueError('SRRDB_CHECK muss true oder false sein.')
    read = read or fetch
    ignored_samples = set()
    reference_data = reference(release, read, ignored_samples=ignored_samples)
    if reference_data is None:
        return f'srrDB: Kein Eintrag für {release}. Übergabe mit lokalen Prüfungen.', {}, False
    expected, archives, reference_name = reference_data
    actual = {relative(name): Path(source) for name, source in files.items()}
    if len(actual) != len(files):
        raise ValueError('srrDB: Doppelte Dateipfade im Transitplan.')
    for path in expected:
        if any(part.startswith('.') for part in path.parts) or any(p in expected for p in path.parents):
            raise ValueError(f'srrDB: Unsicherer oder kollidierender Referenzpfad: {path}.')
    # files already uses xREL's proposed names. The hooks apply the final plan
    # to the original names, including paths nested before direct-file layout.
    original_names = {}
    for original, proposed in (mkv_plan or {}).items():
        old, new = relative(original), relative(proposed)
        if (old.parent != new.parent or new.suffix.lower() != '.mkv'
                or old.name.lower() != new.name.lower() or new not in actual or new in original_names):
            raise ValueError(f'srrDB: Ungültiger MKV-Namensvorschlag: {proposed}.')
        original_names[new] = original
    direct = direct_candidate and not any(path.suffix.lower() == '.nfo' for path in expected)
    if direct:
        if len(actual) != 1:
            raise ValueError('srrDB: Direkte Übergabe erfordert genau eine Datei.')
        folder = None
    # Opt in only when the caller can apply the full replacement transaction.
    # Handle the group once under the original name, outside the CRC rename index.
    duplicates, candidate = _duplicate_nfos(actual, expected) if nfo_duplicates is not None else ({}, None)
    excluded = {name for paths in duplicates.values() for name in paths}
    subtitles = subtitle_path_map(p for p in actual if p.suffix.lower() in SUB_FILES) if mkv_plan is not None else {}
    projected = {(PurePosixPath(p.name) if direct else subtitles.get(p, p)): p
                 for p in actual if p.as_posix() not in excluded}
    # Keep local-only files separate: they are never CRC references or rename targets.
    local_only = archive_members(archives, expected, projected)
    for path, source_name in projected.items():
        if source_name in original_names and sum(
                p.parent == path.parent and p.name.lower() == path.name.lower() for p in expected) > 1:
            raise ValueError(f'srrDB: Mehrdeutige MKV-Schreibweise: {path}.')
    local = {path: file_crc(actual[name]) for path, name in projected.items()}
    # Without a writable plan a caller cannot apply a rename. Keep strict validation.
    renames = _match_names(local, expected) if mkv_plan is not None else {}
    checksums = {renames.get(path, path): crc for path, crc in local.items()}
    problems = []
    requested_nfos = {}
    # Keep the original root for the download and library. Only a caller that
    # can persist the verified transit name may accept an alternate spelling.
    rename_folder = folder is not None and (folder != reference_name or release != reference_name)
    if rename_folder and (transit_plan is None or quote(folder, safe='').lower() != quote(reference_name, safe='').lower()):
        problems.append(f'Release-Ordner erwartet {reference_name!r}, geplant {folder!r}')
    for path in sorted(expected.keys() - checksums.keys()):
        if expected[path] is None and path.suffix.lower() not in SUB_FILES:
            problems.append(f'CRC32-Referenz fehlt: {path}')
        elif path.suffix.lower() != '.nfo':
            problems.append(f'fehlt: {path}')
        else:
            requested_nfos[path] = None
    for path in sorted(checksums.keys() - expected.keys() - local_only):
        problems.append(f'unerwarteter Name/Pfad: {path} (lokal CRC32 {checksums[path]:08X})')
    for path in sorted(expected.keys() & checksums.keys()):
        if expected[path] is None:
            if path.suffix.lower() in SUB_FILES:
                local_only.add(path)
            else:
                problems.append(f'CRC32-Referenz fehlt: {path}')
            continue
        checksum = checksums[path]
        if checksum != expected[path]:
            if path.suffix.lower() == '.nfo':
                requested_nfos[path] = checksum
            else:
                problems.append(f'CRC32 weicht ab: {path} (srrDB {expected[path]:08X}, lokal {checksum:08X})')
    if problems:
        raise ValueError('srrDB: ' + '; '.join(problems) + '. Keine Übergabe an upPollo.')
    validate_subtitles({renames.get(p, p): actual[name] for p, name in projected.items()}, local_only)
    replacements = {}
    messages = []
    if rename_folder:
        messages.append(f'srrDB: Schreibweise für den Transitordner bestätigt: "{reference_name}".')
    elif reference_name != release:
        messages.append(f'srrDB: Schreibweise der Referenz bestätigt: "{release}" -> "{reference_name}".')
    messages.extend(f'srrDB: Sample übersprungen: {path}' for path in sorted(ignored_samples))
    overrides = {str(name): str(path) for name, path in subtitles.items()}
    for path, target in renames.items():
        name = projected[path]
        original = original_names.get(name, str(name))
        overrides[original] = str(name.with_name(target.name) if direct else target)
        if target in requested_nfos:
            reason = 'Original-NFO für den Transit'
        elif name in original_names and path.name.lower() == target.name.lower():
            reason = 'MKV-Schreibweise hat Vorrang vor xREL'
        else:
            reason = f'Transitname laut CRC32 {local[path]:08X}'
        messages.append(f'srrDB: {reason}: "{path}" -> "{target}".')
    for path, local_crc in requested_nfos.items():
        group = duplicates.get(path.as_posix())
        reuse = group and candidate is not None
        if reuse:
            name, data = candidate
        else:
            url = f'https://www.srrdb.com/download/file/{quote(reference_name, safe="")}/{quote(path.as_posix())}'
            try:
                data = read(url)
            except (OSError, ValueError) as error:
                raise ValueError(f'srrDB: Original-NFO {path} nicht abrufbar: {error}. Keine Übergabe an upPollo.') from error
        crc = zlib.crc32(data)
        if crc != expected[path]:
            raise ValueError(f'srrDB: CRC32 der geladenen NFO weicht ab: {path} '
                             f'(srrDB {expected[path]:08X}, Download {crc:08X}). Keine Übergabe an upPollo.')
        if group and not usable_nfo(data):
            raise ValueError('srrDB: Original-NFO ist nicht brauchbar.')
        replacements[path.as_posix()] = data
        if reuse:
            messages.append(f'srrDB: Lokale NFO bestätigt, kein Download erforderlich: {name} -> {path} (CRC32 {crc:08X}).')
        else:
            previous = 'kein lokaler CRC32-Treffer' if group else (
                'lokal fehlend' if local_crc is None else f'lokal {local_crc:08X}')
            messages.append(f'srrDB: Original-NFO geladen und geprüft: {path} ({previous}, Original {crc:08X}).')
        if group:
            messages.append(f'srrDB: {len(group)} lokale NFO-Dateien geprüft, ein Original geplant.')
    if rename_folder:
        transit_plan.update(release=reference_name, transitFolder=reference_name)
    if overrides:
        mkv_plan.update(overrides)
    if duplicates:
        nfo_duplicates.update(duplicates)
    if local_only:
        verified = sum(crc is not None for crc in expected.values())
        messages.append(f'srrDB: Dateien mit bestätigter CRC32: {verified}. Nur lokal geprüfte Untertiteldateien: {len(local_only)}.')
        messages.append(SUBTITLE_WARNING)
    else:
        messages.append(f'srrDB OK: {reference_name}, {len(expected)} Dateinamen, Pfade und CRC32-Prüfsummen stimmen überein.')
    return '\n'.join(messages), replacements, True

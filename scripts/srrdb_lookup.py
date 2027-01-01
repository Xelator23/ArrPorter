"""Find a missing Radarr release name without trusting title similarity."""
import json
from pathlib import Path
import re
import stat

import srrdb_check as srrdb
from client_label import movie_metadata


MAX_DETAILS = 8


def _candidates(word, year, group, read):
    # Only public search terms belong in the URL. No path, download ID or local CRC.
    try:
        search = json.loads(read(f'{srrdb.API}/v1/search/{word}/{group}'))
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        raise ValueError('srrDB: Ungültige Antwort auf die Release-Suche.') from None
    if not isinstance(search, dict) or not isinstance(search.get('results'), list):
        raise ValueError('srrDB: Ungültige Antwort auf die Release-Suche.')
    rows = search['results']
    if search.get('warnings') or str(search.get('resultsCount')) != str(len(rows)):
        raise ValueError('srrDB: Unvollständige Trefferliste bei der Release-Suche.')

    names = set()
    for row in rows:
        name = row.get('release') if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ValueError('srrDB: Release-Name im Suchergebnis fehlt.')
        if (not name.lower().endswith('-' + group) or word not in name.lower()
                or not re.search(rf'[._-]{year}[._-]', name)):
            continue
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._+-]{0,199}', name):
            raise ValueError('srrDB: Unsicherer Release-Name im Suchergebnis.')
        names.add(name)
    if len(names) > MAX_DETAILS:
        raise ValueError('srrDB: Zu viele mögliche Releases für eine eindeutige MKV-Zuordnung.')
    return sorted(names)


def _movie(details):
    """Inspect only the main video, without fetching NFOs or subtitle archives."""
    videos = set()
    for key in ('files', 'archived-files'):
        rows = details.get(key)
        if not isinstance(rows, list):
            raise ValueError('srrDB: Unvollständige Dateiliste bei der Release-Suche.')
        for row in rows:
            path = srrdb.relative(row.get('name') if isinstance(row, dict) else None)
            if (path.suffix.lower() not in srrdb.VIDEOS
                    or any(p.lower() in {'sample', 'samples', 'proof'} for p in path.parts[:-1])
                    or re.search(r'(?:^|[._ -])sample$', path.stem, re.I)):
                continue
            size, crc = row.get('size'), srrdb.api_crc(row, path)
            if path.suffix.lower() != '.mkv' or type(size) is not int or size <= 0 or crc is None:
                raise ValueError('srrDB: MKV-Größe oder CRC32 bei der Release-Suche nicht prüfbar.')
            videos.add((path, size, crc))
    if len(videos) != 1:
        raise ValueError('srrDB: Keine eindeutige Haupt-MKV bei der Release-Suche.')
    _, size, crc = videos.pop()
    return size, crc


def find_release(title, year, group, video, *, read=None):
    """Return one verified canonical name or None for absent clues/no candidates."""
    movie = movie_metadata(title, year)
    if ('year' not in movie or not isinstance(group, str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,30}', group)):
        return None
    # The localized subtitle or part number can differ from the scene title.
    words = re.findall(r'\b[a-z0-9]{3,}\b', movie['title'].lower().partition(':')[0])
    path = Path(video)
    if not words or path.suffix.lower() != '.mkv':
        return None
    read = read or srrdb.fetch
    try:
        candidates = _candidates(max(words, key=len), movie['year'], group.lower(), read)
        if not candidates:
            return None
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or not before.st_size:
            raise ValueError('srrDB: Keine reguläre MKV für die Release-Suche.')
        checksums = {}
        for name in candidates:
            details = srrdb._details(name, read)
            if details is None:
                raise ValueError('srrDB: Release-Details eines Suchtreffers fehlen.')
            size, crc = _movie(details)
            if size == before.st_size:
                checksums.setdefault(crc, set()).add(details['name'])
        if not checksums:
            raise ValueError('srrDB: Keine MKV mit passender Größe in den Suchtreffern.')
        # A match never ends the search early. Another release could contain the same MKV.
        matches = checksums.get(srrdb.file_crc(path), set())
        after = path.lstat()
        if (before.st_ino != after.st_ino or before.st_dev != after.st_dev
                or before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size):
            raise ValueError('srrDB: MKV während der Release-Suche verändert.')
        if not matches:
            raise ValueError('srrDB: CRC32 der MKV stimmt mit keinem Suchtreffer überein.')
        if len(matches) != 1:
            raise ValueError('srrDB: Mehrere Releases mit gleicher MKV-Größe und CRC32.')
        return matches.pop()
    except OSError:
        raise ValueError('srrDB: Release-Suche oder Lesen der MKV fehlgeschlagen.') from None

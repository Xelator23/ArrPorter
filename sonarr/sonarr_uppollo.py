#!/usr/bin/env python3
"""Sonarr 4 aggregate import -> one upPollo upload, with history-backed names."""
import argparse
import contextlib
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from datetime import datetime, timezone
import urllib.request
import urllib.parse
import urllib.error

from sonarr_library import VIDEO_EXTS, checksum, destination, link_extra, publish

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from srrdb_check import check as check_srrdb, store_nfo, usable_nfo
from xrel_check import check as check_xrel

# Only NFO and subtitle sidecars are eligible for Transit. Samples and other
# scene extras must never be copied or uploaded.
EXTRA_EXTS = {'.nfo', '.srt', '.vtt', '.idx', '.sub', '.ass', '.ssa', '.sup', '.ifo'}
LOG_PATH = None

def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')

def log(message):
    line = f'{now()} {message}'
    print(line, flush=True)
    if LOG_PATH is not None:
        with open(LOG_PATH, 'a', encoding='utf-8') as stream:
            stream.write(line + '\n')

def require(test, message):
    if not test:
        raise ValueError(message)

def safe_part(part):
    require(bool(part) and not part.startswith('.') and '/' not in part and '\\' not in part
            and not any(ord(c) < 32 or ord(c) == 127 for c in part), 'Unsicherer Originalname')
    return part

def csv_set(value, delimiter=','):
    values = value.split(delimiter) if value else []
    require(values and all(v.isdigit() for v in values), 'Episoden-/Dateiliste fehlt oder ist ungültig')
    return set(values)

def data_value(record, name):
    return next((v for k, v in record.get('data', {}).items() if k.lower() == name.lower()), '')

def make_plan(event, records, expected_episode_ids=None):
    """Pure validation; no inferred video names and no count-based readiness timer."""
    download = event['sonarr_download_id']
    records = [r for r in records if r.get('downloadId') == download]
    expected = {str(r['episodeId']) for r in records if r.get('eventType') == 'grabbed'}
    if expected_episode_ids is not None:
        require(event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole', 'Alternative Episodenprüfung nur für Blackhole erlaubt')
        expected = set(expected_episode_ids)
    actual = csv_set(event.get('sonarr_episodefile_episodeids', ''))
    require(expected and actual == expected, 'PENDING: Import enthält nicht exakt alle beim Grab erwarteten Episoden')
    paths = event.get('sonarr_episodefile_paths', '').split('|')
    require(paths and all(paths) and len(set(paths)) == len(paths), 'Sammelmeldung ohne eindeutige Dateipfade')
    require(len(paths) == int(event.get('sonarr_episodefile_count', '0')), 'Dateianzahl widerspricht Sammelmeldung')
    source = PurePosixPath(event.get('sonarr_sourcepath', ''))
    require(source.is_absolute(), 'Originaler Downloadpfad fehlt')
    imports = [r for r in records if r.get('eventType') == 'downloadFolderImported'
               and str(r.get('episodeId')) in actual]
    pairs = {(data_value(r, 'droppedPath'), data_value(r, 'importedPath')) for r in imports}
    require(all(a and b for a, b in pairs), 'Historie enthält leere Original-/Importpfade')
    require({b for a, b in pairs} == set(paths) and len(pairs) == len(paths),
            'Historie und Sammelmeldung lassen sich nicht eindeutig zuordnen')
    require({str(r['episodeId']) for r in imports} == actual, 'Importhistorie noch unvollständig')
    # For a single-file import SourcePath may be a file instead of a directory.
    root = source.parent if str(source) in {a for a, b in pairs} else source
    folder = safe_part(root.name)
    videos = []
    for original, imported in sorted(pairs):
        original_path = PurePosixPath(original)
        require(original_path.is_absolute(), 'Originalpfad ist relativ')
        try:
            rel = original_path.relative_to(root)
        except ValueError:
            raise ValueError('Originaldatei liegt außerhalb des Downloadordners')
        for part in rel.parts:
            safe_part(part)
        require(rel.suffix.lower() in {'.mkv', '.mp4'}, 'Nicht unterstütztes Videoformat')
        require(PurePosixPath(imported).suffix.lower() == rel.suffix.lower(), 'Video-Dateiendungen widersprechen sich')
        videos.append({'original': original, 'imported': imported, 'relative': str(rel)})
    require(len({v['relative'] for v in videos}) == len(videos), 'Kollision bei Originalnamen')
    release = event.get('sonarr_release_title', '')
    if not release and event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole':
        release = folder
    require(release and not any(ord(c) < 32 for c in release), 'Release-Titel fehlt')
    return {'root': str(root), 'transitFolder': folder, 'release': release,
            'releaseType': event.get('sonarr_release_releasetype', ''),
            'episodeIds': sorted(actual), 'videos': videos}

def direct_mkv(plan, extras):
    # Match the complete release-group suffix, independently of letter case.
    title = plan.get('release', '').casefold()
    allowed = ('snk', 'weebpinn', 'driftking', 'toonshub', 'pudding-sama')
    return (any(len(title) > len(g) + 1 and title.endswith('-' + g) for g in allowed)
              and len(plan['videos']) == 1 and not extras
              and PurePosixPath(plan['videos'][0]['relative']).suffix.lower() == '.mkv')

def select_transit_layout(plan, extras):
    single = direct_mkv(plan, extras)
    plan['transitKind'] = 'file' if single else 'directory'
    plan['transitName'] = safe_part(PurePosixPath(plan['videos'][0]['relative']).name
                                    if single else plan['transitFolder'])
    if single:
        # Only the transit-relative path changes; the original download path stays recorded.
        plan['videos'][0]['relative'] = plan['transitName']


def transit_spec(record):
    folder = safe_part(record['transitFolder'])
    kind = record.get('transitKind', 'directory')
    require(kind in {'file', 'directory'}, 'Unbekannter Transittyp')
    name = safe_part(record.get('transitName', folder))
    require((kind == 'directory' and name == folder)
            or (kind == 'file' and name.lower().endswith('.mkv')), 'Ungültiger Transitname')
    return kind, name


@contextlib.contextmanager
def transit_locks(base, record, aliases=()):
    _, name = transit_spec(record)
    names = sorted({record['transitFolder'], name, *aliases})
    with contextlib.ExitStack() as stack:
        for value in names:
            stack.enter_context(lock(base / '_state' / (hashlib.sha256(value.encode()).hexdigest() + '.release.lock')))
        yield


def require_empty_upload_target(config, plan, aliases=()):
    special_group = (config.get('SPECIAL_GROUP') and plan['release'].upper().endswith('-' + config['SPECIAL_GROUP'].upper()))
    key = 'CLIENT_SPECIAL_BASE' if special_group else 'CLIENT_UPLOAD_BASE'
    base = Path(config.get(key) or ('/data/torrents/special' if special_group else '/data/torrents/upload'))
    require(base.is_absolute() and base.is_dir(), 'Upload-Zielbasis fehlt oder ist nicht eingebunden: ' + str(base))
    kind, name = transit_spec(plan)
    names = {plan['transitFolder'], *aliases}
    if kind == 'file':
        names.update({name, safe_part(PurePosixPath(name).stem)})
    for value in names:
        target = base / value
        require(not target.exists() and not target.is_symlink(),
                'Upload-Ziel existiert bereits; keine Vermischung erlaubt: ' + str(target))

def collapse_duplicate_folders(plan, extras):
    """Normalize only transit paths; source paths and snapshots stay unchanged."""
    folder = plan['transitFolder']
    items = plan['videos'] + extras
    paths = []
    for item in items:
        path = PurePosixPath(item['relative'])
        require(not path.is_absolute(), 'Absoluter Transit-Dateipfad')
        parts = list(path.parts)
        for part in parts:
            safe_part(part)
        while len(parts) > 1 and parts[0] == folder:
            parts.pop(0)
        paths.append(PurePosixPath(*parts))
    require(len(set(paths)) == len(paths), 'Namenskollision nach Entfernen doppelter Release-Ordner')
    files = set(paths)
    require(not any(parent in files for path in paths for parent in path.parents),
            'Datei-/Ordnerkonflikt nach Entfernen doppelter Release-Ordner')
    changed = sum(item['relative'] != str(path) for item, path in zip(items, paths))
    for item, path in zip(items, paths):
        item['relative'] = str(path)
    return changed

def filter_plan(plan, event, filters, extras=None):
    texts = [event.get('sonarr_release_quality', '') + ' ' + plan['release']]
    qualities = event.get('sonarr_episodefile_qualities', '').split('|')
    paths = event.get('sonarr_episodefile_paths', '').split('|')
    quality_map = dict(zip(paths, qualities))
    texts += [quality_map.get(v['imported'], '') + ' ' + v['relative'] for v in plan['videos']]
    for text in texts:
        allowed_resolution = False
        for row in filters:
            kind, name = row[:2]
            if kind not in {'tag', 'resolution'}:
                continue
            if re.search(r'(^|[-. _/])' + re.escape(name) + r'([-. _/]|$)', text, re.I):
                require(row[2] == 'true', f'FILTER: Gesperrter {kind}: {name}')
                if kind == 'resolution':
                    allowed_resolution = True
        require(allowed_resolution, 'FILTER: Keine erlaubte Auflösung für eine Datei erkannt')
    names = [plan['release']] + [Path(v['relative']).stem for v in plan['videos']]
    for row in filters:
        kind, name = row[:2]
        if kind == 'group':
            require(not any(n.upper().endswith('-' + name.upper()) for n in names), f'FILTER: Gruppe {name} gesperrt')
    if extras is not None:
        filter_nfo(plan, filters, extras)

def filter_nfo(plan, filters, extras):
    names = [plan['release']] + [Path(v['relative']).stem for v in plan['videos']]
    for row in filters:
        kind, name = row[:2]
        if kind == 'nfo' and any(n.upper().endswith('-' + name.upper()) for n in names):
            require(any(x['validNfo'] for x in extras), f'FILTER: Brauchbare NFO für {name} fehlt')

def write_json(path, value):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.state-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

@contextlib.contextmanager
def lock(path):
    import fcntl
    with open(path, 'a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def http_json(url, payload=None, headers=None):
    opener = urllib.request.build_opener(NoRedirect())
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers=headers or {})
    if data is not None:
        request.add_header('Content-Type', 'application/json')
    with opener.open(request, timeout=60) as response:
        return json.load(response)

def history(config, download):
    result = []
    for page in range(1, 1001):
        query = urllib.parse.urlencode({'downloadId': download, 'page': page, 'pageSize': 250})
        obj = http_json(config['SONARR_URL'].rstrip('/') + '/api/v3/history?' + query,
                        headers={'X-Api-Key': config['SONARR_API_KEY']})
        records = obj.get('records')
        require(isinstance(records, list), 'Ungültige Sonarr-Historie')
        result.extend(records)
        if len(result) >= int(obj['totalRecords']):
            return result
        require(bool(records), 'Leere Seite vor Ende der Sonarr-Historie')
    raise ValueError('Historie zu groß; manuell prüfen')

def blackhole_expected(config, event):
    series = event.get('sonarr_series_id', '')
    season = event.get('sonarr_episodefile_seasonnumber', '')
    require(series.isdigit() and season.isdigit(), 'Blackhole: Serien-/Staffel-ID fehlt')
    episodes = http_json(config['SONARR_URL'].rstrip('/') + '/api/v3/episode?' +
                        urllib.parse.urlencode({'seriesId': series}),
                        headers={'X-Api-Key': config['SONARR_API_KEY']})
    require(isinstance(episodes, list), 'Blackhole: Episodenliste ungültig')
    expected = {str(e['id']) for e in episodes if e.get('seasonNumber') == int(season)}
    actual = csv_set(event.get('sonarr_episodefile_episodeids', ''))
    if event.get('sonarr_release_releasetype') == 'SingleEpisode':
        require(len(actual) == 1 and actual <= expected, 'Blackhole: Einzelfolge nicht eindeutig zugeordnet')
        return actual
    require(event.get('sonarr_release_releasetype') == 'SeasonPack' and expected and actual == expected,
            'Blackhole: Pack enthält nicht exakt alle Episoden der Sonarr-Staffelliste')
    return expected

def check_indexer(event, config, filters):
    client = event.get('sonarr_download_client_type', '').lower()
    if client in {'sabnzbd', 'nzbget'}:
        inspection = event.get('sonarr_release_indexer', '')
        require(bool(inspection), 'Usenet-Indexer fehlt in Sammelmeldung')
    elif client == 'usenet blackhole':
        log('Blackhole: Ursprüngliche Downloadseite unbekannt; Quellenfilter entfällt. Release- und Vollständigkeitsprüfungen bleiben aktiv.')
        return
    elif client == 'qbittorrent':
        download = event['sonarr_download_id']
        require(re.fullmatch(r'(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})', download), 'Torrent-Hash ungültig')
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(jar))
        base = config['QBIT_URL'].rstrip('/')
        credentials = urllib.parse.urlencode({'username': config['QBIT_USER'], 'password': config['QBIT_PASS']}).encode()
        with opener.open(base + '/api/v2/auth/login', data=credentials, timeout=30) as resp:
            require(resp.read().strip() == b'Ok.', 'qBittorrent-Login fehlgeschlagen')
        with opener.open(base + '/api/v2/torrents/trackers?' + urllib.parse.urlencode({'hash': download}), timeout=30) as resp:
            trackers = json.load(resp)
        require(isinstance(trackers, list), 'Ungültige Tracker-Antwort')
        inspection = '\n'.join(t['url'] for t in trackers if re.match(r'^(https?|udp|wss?)://', t.get('url', ''), re.I))
        require(bool(inspection), 'Keine echten Tracker gefunden')
    else:
        raise ValueError('Nicht unterstützter Download-Client: ' + client)
    for row in filters:
        if row[0] == 'indexer':
            require(row[1].lower() not in inspection.lower(), 'FILTER: Gesperrte Quelle: ' + row[1])

def blackhole_episode_root(config, event, grab, other_paths):
    """Only a live, release-specific Sxx/SxxEyy pair can replace a missing queue path."""
    from pack_verify import _pack_root
    src = Path(event.get('sonarr_episodefile_sourcepath', ''))
    folder = Path(event['sonarr_episodefile_sourcefolder'])
    base = Path(config.get('BLACKHOLE_BASE') or '/data/downloads/complete/tv')
    if (folder.parent.parent != base or not folder.is_dir() or src.parent != folder
            or src.suffix.lower() not in {'.mkv', '.mp4'}):
        return None
    season = event.get('sonarr_episodefile_seasonnumber', '')
    episode = event.get('sonarr_episodefile_episodenumbers', '')
    if not all(re.fullmatch(r'[1-9][0-9]*', n) for n in (season, episode)):
        return None
    root = _pack_root(config, event, grab, int(season), True)
    if (event.get('sonarr_release_releasetype', '') not in ('', 'SeasonPack')
            or event.get('sonarr_release_title', '') not in ('', root.name)):
        return None
    # Avoid generic series folders, other release groups and mixed collections.
    pack = re.fullmatch(r'(.+[._ -]S[0-9]{1,3})([._ ].+-[\w.-]+)', root.name, re.I)
    if not pack:
        return None
    pattern = re.compile(re.escape(pack[1]) + r'E([0-9]{1,4})' + re.escape(pack[2]), re.I)
    part = pattern.fullmatch(folder.name)
    if not part or int(part[1]) != int(episode):
        return None
    for path in (Path(config['TRANSIT_BASE']), Path(event['sonarr_series_path']), *other_paths):
        require(path.is_absolute() and not (root.is_relative_to(path) or path.is_relative_to(root)),
                'Pack-Quellordner überschneidet sich mit einem anderen Pfad')
    for sibling in root.iterdir():
        if sibling.is_dir() and sibling.name.casefold() not in {'subs', 'sample', 'samples'}:
            require(pattern.fullmatch(sibling.name), 'Fremder Unterordner im Staffelpack')
        elif sibling.suffix.lower() in VIDEO_EXTS:
            raise ValueError('Zusätzliches Video direkt im Pack-Hauptordner')
    return root


def pack_capture_root(config, event, grab, *, first_live=False):
    """Prefer the queue's download identity, even for a manual Blackhole import."""
    blackhole = event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole'
    if grab is None and not blackhole:
        return None
    if grab is not None and grab.get('sonarr_release_releasetype') != 'SeasonPack':
        return None
    download = event['sonarr_download_id']
    if grab is not None:
        require(grab.get('sonarr_download_id') == download and
                grab.get('sonarr_series_id') == event.get('sonarr_series_id'), 'Pack-Zuordnung widerspricht Grab')
    roots = set()
    fallback = blackhole and first_live
    other_paths = set()
    for page in range(1, 101):
        query = urllib.parse.urlencode({'page': page, 'pageSize': 250})
        obj = http_json(config['SONARR_URL'].rstrip('/') + '/api/v3/queue?' + query,
                        headers={'X-Api-Key': config['SONARR_API_KEY']})
        for row in obj['records']:
            output = row.get('outputPath')
            if row.get('downloadId') != download:
                if fallback and output:
                    other_paths.add(Path(output))
            elif str(row.get('seriesId')) == event['sonarr_series_id']:
                if output:
                    roots.add(output)
            elif blackhole:
                # Unmatched imports may still be in the queue without a series.
                # A known conflicting series or folder always vetoes inference.
                if row.get('seriesId') not in (None, '', 0, '0'):
                    return None
                if output and Path(output) != Path(event['sonarr_episodefile_sourcefolder']).parent:
                    fallback = False
        if page * 250 >= obj['totalRecords']:
            break
    else:
        raise ValueError('Queue zu groß für eindeutige Pack-Zuordnung')
    if not roots:
        return blackhole_episode_root(config, event, grab, other_paths) if fallback else None
    require(len(roots) == 1, 'Mehrdeutiger Pack-Quellordner')
    root = Path(roots.pop())
    folder = Path(event.get('sonarr_episodefile_sourcefolder', ''))
    require(root.is_absolute() and folder.is_absolute() and
            (folder == root or root in folder.parents), 'Queue-Pfad enthält Episodenordner nicht')
    # Conservative boundary: an unexpected queue layout needs explicit inspection.
    if blackhole:
        base = Path(config.get('BLACKHOLE_BASE') or '/data/downloads/complete/tv')
        require(base.is_absolute() and root.parent == base, 'Blackhole: Queue-Ordner liegt nicht direkt unter BLACKHOLE_BASE')
    else:
        require(root.name == grab.get('sonarr_release_title'), 'Queue-Packordner weicht vom Grab-Namen ab')
    return root

def capture_marker(root, spool):
    return spool / (hashlib.sha256(str(Path(root)).encode()).hexdigest() + '.capture')

def saved_extra(spool, key, *, nfos_only=False):
    """Derive the trusted path from the job, including for old/replayed captures."""
    require(re.fullmatch(r'[a-f0-9]{64}', key), 'Ungültige Extras-Sicherungsreferenz')
    record = spool / (key + '.json')
    snapshot = spool / (key + '.extra')
    require(record.is_file() and record.resolve() == record, 'Extras-Sicherung fehlt oder wird umgeleitet')
    item = json.loads(record.read_text(encoding='utf-8'))
    require(hashlib.sha256(item['original'].encode()).hexdigest() == key and item['snapshot'] == str(snapshot),
            'Falsche Extras-Zuordnung')
    if nfos_only and Path(item['original']).suffix.lower() != '.nfo':
        return None
    require(snapshot.is_file() and snapshot.resolve() == snapshot, 'Extras-Sicherung fehlt oder wird umgeleitet')
    require(checksum(snapshot) == item['sha256'], 'Extras-Sicherung wurde verändert')
    return {field: item[field] for field in ('original', 'snapshot', 'sha256')}

def capture_records(root, spool, *, nfos_only=False):
    """Only records referenced by the successful scan of this exact source are valid."""
    marker = capture_marker(root, spool)
    require(not marker.is_symlink(), 'Umgeleitete Extras-Sicherung')
    if not marker.is_file():
        return None
    saved = json.loads(marker.read_text(encoding='utf-8'))
    if saved.get('root') != str(Path(root)) or saved.get('complete') is not True:
        return None
    records = []
    for key in saved['files']:
        item = saved_extra(spool, key, nfos_only=nfos_only)
        if item is None:
            continue
        records.append((Path(item['original']), Path(item['snapshot']), item['sha256']))
    return records

def capture_available(root, spool):
    return capture_records(root, spool) is not None

def capture_extras(root, spool, *, single_video=None):
    """Keep hardlinks while the download is still available, even if Sonarr later unlinks it."""
    root = Path(root)
    if not root.is_dir():
        return False
    require(root.is_absolute() and not root.is_symlink() and root.resolve() == root.absolute(), 'Extras-Quellordner wird umgeleitet')
    require(root != root.parent and root != spool and root not in spool.parents and spool not in root.parents,
            'Ungültige oder überlappende Extras-Quelle')
    # Invalidate an earlier success before a fresh scan, so a failed scan cannot
    # leave a stale complete marker usable at the next aggregate event.
    scope = single_video or root
    marker = capture_marker(scope, spool)
    marker.unlink(missing_ok=True)
    files = []
    def walk_error(error):
        raise error
    for directory, dirs, names in os.walk(root, onerror=walk_error, followlinks=False):
        dirs[:] = [d for d in dirs if d.casefold() not in {'sample', 'samples'}]
        if single_video:
            dirs.clear()
            prefix = single_video.stem.casefold() + '.'
            names = [name for name in names if name.casefold().startswith(prefix)]
        require(not any((Path(directory) / d).is_symlink() for d in dirs), 'Extras-Unterordner ist ein Symlink')
        files.extend(Path(directory) / name for name in names)
    captured_keys = []
    for file in files:
        if file.suffix.lower() not in EXTRA_EXTS:
            continue
        require(file.is_file() and not file.is_symlink() and file.resolve() == file.absolute(), 'Extra ist umgeleitet')
        key = hashlib.sha256(str(file).encode()).hexdigest()
        target = spool / (key + '.extra')
        digest = checksum(file)
        record = spool / (key + '.json')
        require(not record.is_symlink() and not target.is_symlink(), 'Umgeleitete Extras-Sicherung')
        captured_keys.append(key)
        if record.exists():
            require(saved_extra(spool, key)['sha256'] == digest, 'Extra wurde während des Imports verändert')
            continue
        if target.exists():
            # A previous process may have stopped after link() but before write_json().
            require(target.samefile(file), 'Unbekannte Datei am Ziel der Extras-Sicherung')
        else:
            link_extra(file, target, digest)
        write_json(record, {'original': str(file), 'snapshot': str(target), 'sha256': digest})
    # Zero extras is a valid result, but only after a successful directory scan.
    write_json(marker, {'root': str(scope), 'complete': True, 'files': captured_keys, 'capturedAt': now()})
    return True

def extras_for(plan, spool, imdb, *, single_video=None, check_duplicates=False):
    extras = []
    root = Path(plan['root'])
    nfo_folders = {}
    for record in sorted(spool.glob('*.json')):
        item = saved_extra(spool, record.stem)
        try:
            rel = Path(item['original']).relative_to(root)
        except ValueError:
            continue
        # An earlier per-file event may have captured the whole shared directory.
        if single_video and (len(rel.parts) != 1 or not rel.name.casefold().startswith(single_video.stem.casefold() + '.')):
            continue
        for part in rel.parts:
            safe_part(part)
        require(rel.suffix.lower() in EXTRA_EXTS, 'Unzulässige Extras-Datei')
        if any(part.casefold() in {'sample', 'samples'} for part in rel.parts[:-1]):
            continue
        item['relative'] = rel.as_posix()
        item['validNfo'] = False
        if rel.suffix.lower() == '.nfo':
            item['validNfo'] = usable_nfo(Path(item['snapshot']).read_bytes())
            if check_duplicates:
                nfo_folders.setdefault(rel.parent, []).append(item)
            # Series packs may legitimately contain episode IMDb IDs: retain Sonarr IDs.
            if not item['validNfo']:
                continue
        extras.append(item)
    # Keep even empty files and MediaInfo dumps in a candidate set until srrDB
    # can select the original. Never publish an unverified, unusable candidate.
    for group in nfo_folders.values():
        if len(group) > 1:
            extras.extend(item for item in group if not item['validNfo'])
    return extras

def library_source(config, event, spool):
    """Prefer the completed download path. Its parent can contain unrelated jobs."""
    if event.get('sonarr_episodefile_paths'):
        return Path(event.get('sonarr_sourcepath', ''))
    folder = Path(event.get('sonarr_episodefile_sourcefolder', ''))
    original = Path(event.get('sonarr_episodefile_sourcepath', ''))
    if original.is_absolute():
        require(not event.get('sonarr_episodefile_sourcefolder') or folder == original.parent,
                'Originaldatei und Quellordner widersprechen sich')
        folder = original.parent
    grab_path = spool.parent / 'grab.json'
    grab = json.loads(grab_path.read_text(encoding='utf-8')) if grab_path.is_file() else {}
    titles = {title.casefold() for title in (event.get('sonarr_release_title'), grab.get('sonarr_release_title')) if title}
    blackhole = event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole'
    for candidate in (folder, *folder.parents):
        if candidate.name.casefold() in titles or (blackhole and config.get('BLACKHOLE_BASE')
                                                  and candidate.parent == Path(config['BLACKHOLE_BASE'])):
            return candidate
    # A loose video can share its directory with unrelated downloads.
    if original.is_absolute() and folder.name.casefold() != original.stem.casefold():
        return original
    return folder


def library_records(source, spool, single):
    records = capture_records(source, spool)
    if records or single:
        return records
    # A renamed download can leave only per-episode captures. Accept them only
    # below the release directory confirmed by On Import Complete for this job.
    recovered = {}
    for marker in spool.glob('*.capture'):
        require(not marker.is_symlink(), 'Umgeleitete Extras-Sicherung')
        scope = Path(json.loads(marker.read_text(encoding='utf-8'))['root'])
        if source not in scope.parents:
            continue
        require(marker == capture_marker(scope, spool), 'Falsche Extras-Zuordnung')
        for item in capture_records(scope, spool) or []:
            recovered[item[0]] = item
    if recovered:
        log('Extras: Übernehme die gesicherten Extras aus den Einzelmeldungen.')
        return list(recovered.values())
    return records


def library_import(config, event, spool, dry_run):
    """Capture on per-file callbacks and publish once the actual season folder is known."""
    source = library_source(config, event, spool)
    require(source.is_absolute() and '..' not in source.parts and source != source.parent
            and source.resolve() == source, 'Unsicherer Extras-Quellpfad')
    single = not source.is_dir() and source.suffix.lower() in VIDEO_EXTS
    root = source.parent if single else source
    if not single and config.get('BLACKHOLE_BASE'):
        require(root != Path(config['BLACKHOLE_BASE']), 'Gemeinsamer Blackhole-Ordner ist kein Release')
    base = spool.parents[2]
    series = Path(event.get('sonarr_series_path', ''))
    require(series.is_absolute() and series.resolve() == series and series.is_dir()
            and series != series.parent, 'Unsicherer Serienordner')
    require(root != root.parent and all(root != other and root not in other.parents and other not in root.parents
                                       for other in (series, base)), 'Quelle, Serie und Transit müssen getrennt sein')
    aggregate = bool(event.get('sonarr_episodefile_paths'))
    if aggregate:
        dest = destination(series, event)
    marker = capture_marker(source, spool)
    # Sonarr may have emptied the download directory by the final callback.
    # Keep the first complete snapshot for this job, even if the directory survives.
    if not marker.is_file():
        capture_extras(root, spool, single_video=source if single else None)
    if not aggregate:
        log('Extras: Quellpfad gesichert. Warte auf On Import Complete.' if marker.is_file()
            else 'WARNING: Quellpfad bei der Einzelmeldung bereits entfernt.')
        return
    records = library_records(source, spool, single)
    require(records is not None, 'Kein Downloadordner und keine passende Extras-Sicherung')
    files = []
    for original, snapshot, digest in records:
        rel = original.relative_to(root)
        require(rel.suffix.lower() in EXTRA_EXTS, 'Unzulässige Extras-Datei')
        for part in rel.parts:
            safe_part(part)
        if single:
            require(len(rel.parts) == 1 and rel.name.casefold().startswith(source.stem.casefold() + '.'),
                    'Extra gehört nicht zur Einzeldatei')
        if any(part.casefold() in {'sample', 'samples'} for part in rel.parts[:-1]):
            continue
        if rel.suffix.lower() == '.nfo' and not usable_nfo(snapshot.read_bytes()):
            continue
        files.append((rel, snapshot, digest))
    publish_extras(dest, files, dry_run, extras_only=True, pack='|' in event['sonarr_episodefile_paths'])


def publish_extras(dest, files, dry_run, *, extras_only=False, pack=False):
    if pack:
        # Flatten only library NFOs. The transit plan keeps the original episode directories.
        nfos = [rel.name.casefold() for rel, _, _ in files if rel.suffix.lower() == '.nfo']
        require(len(set(nfos)) == len(nfos), 'Mehrere NFOs mit demselben Zielnamen.')
        files = [(Path(rel.name) if rel.suffix.lower() == '.nfo' else rel, snapshot, digest)
                 for rel, snapshot, digest in files]
    count = publish(dest, files, dry_run)
    links = '1 Hardlink' if count == 1 else f'{count} Hardlinks'
    action = f'DRY RUN OK: {links} geplant' if dry_run else f'EXTRAS OK: {links} angelegt'
    suffix = ' Kein Upload.' if extras_only else ''
    log(f'{action}, {len(files) - count} bereits identisch. Ziel: {dest}.{suffix}')


def repair_duplicate_nfos(stack, root, library, originals, canonical, data, snapshot, dry_run, update_source):
    """Keep the original download structure even if Transit folded a repeated folder."""
    from nfo_repair import repair_nfos
    candidates = {Path(item['original']): item['sha256'] for item in originals}
    parents = {p.parent for p in candidates}
    require(len(parents) == 1 and len(candidates) == len(originals) > 1,
            'srrDB: NFOs stammen nicht aus demselben Quellordner.')
    target = parents.pop() / safe_part(PurePosixPath(canonical).name)
    for item in originals:
        old = Path(item['snapshot'])
        require(old.is_file() and old.resolve() == old and checksum(old) == item['sha256'],
                'Extras-Sicherung wurde während der NFO-Prüfung verändert')
        original = Path(item['original'])
        if update_source and os.path.lexists(original):
            require(not original.is_symlink() and original.resolve() == original and original.samefile(old),
                    'Download-NFO seit der Sicherung ersetzt')
    if update_source:
        stack.enter_context(repair_nfos(root, candidates, target, data, dry_run=dry_run, source=True))
    local = {library / path.relative_to(root): digest for path, digest in candidates.items()}
    stack.enter_context(repair_nfos(library, local, library / target.relative_to(root), data,
                                    link=snapshot, dry_run=dry_run))


def payload_for(plan, event, dest, config):
    imdb = event.get('sonarr_series_imdbid', '')
    tmdb = event.get('sonarr_series_tmdbid', '') or '0'
    require(not imdb or re.fullmatch(r'tt\d{7,10}', imdb), 'Ungültige Serien-IMDb-ID')
    require(tmdb.isdigit(), 'Ungültige Serien-TMDb-ID')
    require(imdb or int(tmdb) > 0, 'Keine Serien-IMDb/TMDb-ID; TVDb ist kein Ersatzfeld in dieser API')
    return {'APIKey': config['API_KEY'], 'Path': str(dest), 'IMDBID': imdb,
            'TMDBID': int(tmdb), 'ForceTvShow': True,
            'Category': config.get('SPECIAL_GROUP') if (config.get('SPECIAL_GROUP') and plan['release'].upper().endswith('-' + config['SPECIAL_GROUP'].upper())) else None}

def validate_config(config):
    mode = config.get('SONARR_EXTRAS_ONLY', 'false')
    require(mode in {'true', 'false'}, 'SONARR_EXTRAS_ONLY muss true oder false sein')
    extras_only = mode == 'true'
    required = ['TRANSIT_BASE'] if extras_only else ['SONARR_URL', 'SONARR_API_KEY', 'UPPOLLO_URL', 'API_KEY', 'TRANSIT_BASE']
    for name in required:
        require(bool(config.get(name)), 'Konfiguration fehlt: ' + name)
    require(config.get('DRY_RUN', 'true') in {'true', 'false'}, 'DRY_RUN muss true oder false sein')
    recovery_mode = 'off'
    if not extras_only:
        require(config.get('XREL_CHECK', 'true') in {'true', 'false'}, 'XREL_CHECK muss true oder false sein')
        require(config.get('SRRDB_CHECK', 'true') in {'true', 'false'}, 'SRRDB_CHECK muss true oder false sein')
        from pack_recovery import settings
        recovery_mode, _ = settings(config)
    return extras_only, recovery_mode


def run(config, event, args):
    global LOG_PATH
    LOG_PATH = None
    extras_only, recovery_mode = validate_config(config)
    if event.get('sonarr_eventtype') == 'Test' or args.check:
        if extras_only:
            action = 'Probelauf' if config.get('DRY_RUN', 'true') == 'true' or args.dry_run else 'Hardlinks aktiv'
            log(f'CHECK OK: Sonarr übernimmt nur lokale Extras ({action}). Kein Netzwerkzugriff, kein Upload.')
            return
        from uppollo_connection_test import check_connection
        log(check_connection(config))
        return
    if event.get('sonarr_eventtype') not in {'Grab', 'Download'}:
        return
    download = event.get('sonarr_download_id', '')
    series_id = event.get('sonarr_series_id', '')
    require(download and series_id.isdigit(), 'Download-ID oder Serien-ID fehlt')
    base = Path(config['TRANSIT_BASE'])
    require(base.is_absolute() and str(base) != '/', 'Unsicherer Transit-Basispfad')
    base.mkdir(parents=True, exist_ok=True, mode=0o755)
    if not extras_only:
        base.chmod(0o755)
    base = base.resolve()
    series_path = event.get('sonarr_series_path')
    if series_path:
        series_root = Path(series_path).resolve(strict=True)
        require(base != series_root and base not in series_root.parents and series_root not in base.parents, 'Transit und Bibliothek überlappen')
    for name in ['_state', '_logs', '_events']:
        (base / name).mkdir(exist_ok=True)
        require(not (base / name).is_symlink(), 'Umgeleiteter Arbeitsordner')
    job = hashlib.sha256(('sonarr\n' + series_id + '\n' + download).encode()).hexdigest()
    LOG_PATH = base / '_logs' / (job + '.log')
    if (not extras_only and event['sonarr_eventtype'] == 'Download'
            and (config.get('AUTO_CLEANUP') == 'true'
                 or ('SONARR_PACK_RECOVERY' in config and recovery_mode != 'off'))
            and config.get('DRY_RUN', 'true') == 'false' and not args.dry_run):
        try:
            from auto_cleanup import start
            log(start('sonarr', base))
        except (OSError, ValueError) as error:
            log('WARNING: Automatischer Cleanup konnte nicht gestartet werden: ' + str(error))
    spool = base / '_events' / job
    spool.mkdir(exist_ok=True)
    require(not spool.is_symlink(), 'Umgeleiteter Auftragsordner')
    extras_spool = spool / ('library-extras' if extras_only else 'extras')
    extras_spool.mkdir(exist_ok=True)
    require(not extras_spool.is_symlink(), 'Umgeleitete Extras-Sicherung')
    with lock(base / '_state' / (job + '.lock')):
        ignored = None
        if event['sonarr_eventtype'] == 'Download' and not extras_only:
            from pack_recovery import note_event, previous_report
            prior = previous_report(spool)
            ignored = prior if prior.get('status') == 'ignored' else None
            if event.get('sonarr_episodefile_paths') and (ignored or prior.get('manualOnly')):
                # Preserve the single-file callbacks until the user explicitly submits the pack.
                log('SKIP: Staffel manuell ignoriert. Keine Übergabe an upPollo.' if ignored else
                    'SKIP: Wiederaufgenommene Staffel wartet auf manuelle Freigabe.')
                return
            note_event(config, spool, event, args, sys.modules[__name__])
        first_live = (not getattr(args, 'replay', None) and not (spool / 'latest-event.json').exists()
                      and not any(spool.glob('import-*.json')))
        write_json(spool / ('grab.json' if event['sonarr_eventtype'] == 'Grab' else 'latest-event.json'), event)
        if event['sonarr_eventtype'] == 'Grab':
            log('GRAB gespeichert: ' + job)
            return
        if extras_only:
            library_import(config, event, extras_spool, config.get('DRY_RUN', 'true') == 'true' or args.dry_run)
            return
        # Per-file callbacks only capture extras. Never submit an episode of a pack here.
        if not event.get('sonarr_episodefile_paths'):
            event_key = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
            write_json(spool / ('import-' + event_key + '.json'), event)
            folder = event.get('sonarr_episodefile_sourcefolder', '')
            grab_path = spool / 'grab.json'
            is_blackhole = event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole'
            if folder and (grab_path.is_file() or is_blackhole):
                grab = json.loads(grab_path.read_text(encoding='utf-8')) if grab_path.is_file() else None
                try:
                    root = pack_capture_root(config, event, grab, first_live=first_live)
                    if root is not None:
                        if capture_available(root, extras_spool) or capture_extras(root, extras_spool):
                            log('Extras: Pack-Hauptordner vollständig gesichert: ' + str(root))
                        else:
                            log('WARNING: Pack-Hauptordner bereits nicht mehr verfügbar: ' + str(root))
                except (ValueError, OSError, KeyError) as error:
                    log('WARNING: Frühe Pack-Sicherung nicht möglich: ' + str(error))
            if folder:
                # Never retain hardlinks to unrelated jobs under the shared Blackhole root.
                shared = is_blackhole and Path(folder) == Path(config.get('BLACKHOLE_BASE') or '/data/downloads/complete/tv')
                original = Path(event.get('sonarr_episodefile_sourcepath', '')) if shared else None
                if shared and (original.parent != Path(folder) or original.suffix.lower() not in VIDEO_EXTS):
                    log('Extras: Gemeinsamer Blackhole-Ordner. Warte auf eindeutigen Videopfad.')
                elif capture_extras(folder, extras_spool, single_video=original):
                    log('Extras: Sicherung bestätigt für ' + str(original or folder))
                else:
                    log('WARNING: Extras-Quellordner bereits bei Einzelmeldung nicht verfügbar: ' + folder)
            if ignored:
                from pack_recovery import link_ignored_nfos
                link_ignored_nfos(config, spool, ignored, sys.modules[__name__], dry_run=args.dry_run)
            else:
                log('Einzelmeldung gespeichert; warte auf On Import Complete: ' + job)
            return
        return process_pack(config, event, args, base, spool, job)


def process_pack(config, event, args, base, spool, job, *, recovered=False):
    """Process a complete import or a verified reconstruction under the same job lock."""
    state_path = base / '_state' / (job + '.json')
    if os.path.lexists(state_path):
        log('SKIP: Auftrag besitzt bereits einen Status; kein erneuter POST: ' + job)
        return
    extras_spool = spool / 'extras'
    download = event['sonarr_download_id']
    series_path = event.get('sonarr_series_path')
    series_root = Path(series_path).resolve(strict=True) if series_path else None
    records = history(config, download)
    expected = blackhole_expected(config, event) if event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole' else None
    plan = make_plan(event, records, expected)
    root = Path(plan['root'])
    require(series_path and Path(series_path) == series_root and series_root != series_root.parent,
            'Unsicherer Serienordner')
    require(root.is_absolute() and root != root.parent and root.resolve() == root
            and all(root != other and root not in other.parents and other not in root.parents
                    for other in (series_root, base)), 'Quelle, Serie und Transit müssen getrennt sein')
    source = event.get('sonarr_sourcepath')
    single = (Path(source) if source and len(plan['videos']) == 1
              and source == plan['videos'][0].get('original') else None)
    if not single and event.get('sonarr_download_client_type', '').lower() == 'usenet blackhole':
        require(root != Path(config.get('BLACKHOLE_BASE') or '/data/downloads/complete/tv'),
                'Gemeinsamer Blackhole-Ordner ist kein Release')
    # A later download might already be using the same directory.
    captured = not recovered and capture_extras(plan['root'], extras_spool, single_video=single)
    # Only the manual recovery path can supply this proof after checking all
    # episode manifests, file IDs and import history under the job lock.
    episode_proof = getattr(args, 'episode_proof', None) if recovered else None
    secured = episode_proof or captured or capture_available(single or root, extras_spool) or (
        single is not None and capture_available(root, extras_spool))
    confirmed_snapshot = bool(getattr(args, 'saved_extras_confirmed', False))
    require(secured or args.no_extras_confirmed or confirmed_snapshot,
            'Originalordner nicht mehr verfügbar: Vollständigkeit der Extras unbekannt. Kein Upload. Für bestätigte extrasfreie Replay-Aufträge --no-extras-confirmed nutzen.')
    if episode_proof:
        log('Wiederherstellung: Geprüfte Folgenordner verwendet. Hauptordner nicht gesichert.')
    elif recovered:
        log('Wiederherstellung: Verifizierte Sicherung des Staffelpacks verwendet.')
    elif secured and not captured:
        log('Extras: Verifizierte Sicherung aus der Einzelmeldung verwendet; Originalordner inzwischen entfernt.')
    extras = extras_for(plan, extras_spool, event.get('sonarr_series_imdbid', ''), single_video=single,
                        check_duplicates=config.get('SRRDB_CHECK', 'true') == 'true')
    if confirmed_snapshot:
        require(bool(extras), 'Bestätigte Extras-Sicherung ist leer')
        log('Extras: Vollständigkeit der vorhandenen Sicherung vom Betreiber für diesen Replay bestätigt.')
    filters = json.loads(config['FILTERS_JSON'])
    check_indexer(event, config, filters)
    filter_plan(plan, event, filters)
    collapsed = collapse_duplicate_folders(plan, extras)
    if collapsed:
        log(f'Transit: Doppelte gleichnamige Release-Ordner bei {collapsed} Dateien entfernt.')
    for video in plan['videos']:
        file = Path(video['imported'])
        require(file.is_file() and not file.is_symlink(), 'Importvideo fehlt oder ist ein Symlink')
        require(series_root in file.resolve().parents, 'Video liegt außerhalb der Serie')
        require(file.stat().st_size > 0 and file.stat().st_dev == base.stat().st_dev, 'Video leer oder auf anderem Dateisystem')
    require(len({x['relative'] for x in plan['videos'] + extras}) == len(plan['videos'] + extras), 'Namenskollision in Transit')
    report, corrections = check_xrel(plan['release'], [item['relative'] for item in plan['videos'] + extras],
                                     enabled=config.get('XREL_CHECK', 'true'), log=log)
    log(report)
    files = {corrections.get(item['relative'], item['relative']): item.get('imported') or item['snapshot']
             for item in plan['videos'] + extras}
    nfos = {item['relative']: item for item in extras if item['relative'].lower().endswith('.nfo')}
    duplicates = {}
    source_release, source_folder = plan['release'], plan['transitFolder']
    report, replacements = check_srrdb(source_release, source_folder, files, transit_plan=plan,
                                       enabled=config.get('SRRDB_CHECK', 'true'),
                                       direct_candidate=direct_mkv(plan, extras), mkv_plan=corrections,
                                       **({'nfo_duplicates': duplicates} if len(nfos) > 1 else {}))
    log(report)
    if duplicates:
        removed = {name for group in duplicates.values() for name in group}
        require(len(duplicates) == 1 and duplicates.keys() == replacements.keys() and removed == nfos.keys(),
                'srrDB: Unvollständiger NFO-Ersatzplan.')
        extras = [item for item in extras if item['relative'] not in removed]
    else:
        for name, item in nfos.items():
            require(item['validNfo'], f'srrDB: Mehrdeutige NFO-Zuordnung unter {PurePosixPath(name).parent}.')
    for item in plan['videos'] + extras:
        item['relative'] = corrections.get(item['relative'], item['relative'])
    by_name = {item['relative']: item for item in extras}
    for rel, data in replacements.items():
        if rel not in by_name:
            item = dict(relative=rel)
            extras.append(item)
            by_name[rel] = item
        digest = hashlib.sha256(data).hexdigest()
        snapshot = extras_spool / ('srrdb-' + digest + '.extra')
        by_name[rel].update(validNfo=usable_nfo(data), sha256=digest, snapshot=str(snapshot))
    filter_nfo(plan, filters, extras)
    select_transit_layout(plan, extras)
    kind, transit_name = transit_spec(plan)
    dest = base / transit_name
    # A previous import may still occupy the spelling used before srrDB verification.
    aliases = {safe_part(source_folder)} - {plan['transitFolder']}
    if source_release != plan['release']:
        aliases.add(safe_part(source_release))
    require_empty_upload_target(config, plan, aliases)
    payload = payload_for(plan, event, dest, config)
    dry_run = config.get('DRY_RUN', 'true') == 'true' or args.dry_run
    plan['extras'] = extras
    if episode_proof:
        plan['episodeProof'] = episode_proof
        if not dry_run:
            from pack_recovery import read
            require(read(spool / 'recovery-plan.json') == plan,
                    'Der Plan hat sich geändert. Folgenordner erneut testen.')
    for rel, data in replacements.items():
        snapshot = Path(by_name[rel]['snapshot'])
        if snapshot.exists() or snapshot.is_symlink():
            require(snapshot.is_file() and snapshot.resolve() == snapshot
                    and checksum(snapshot) == by_name[rel]['sha256'], 'srrDB-NFO-Sicherung wurde verändert')
        elif not (dry_run and rel in duplicates):
            store_nfo(snapshot, data)
    if not recovered:
        write_json(spool / 'plan.json', plan)
    with transit_locks(base, plan, aliases), contextlib.ExitStack() as repairs:
        require(not dest.exists() and not dest.is_symlink(), 'Transitpfad existiert bereits; wird nicht verändert')
        for alias in aliases:
            require(not os.path.lexists(base / alias), 'Transit existiert bereits in ursprünglicher Schreibweise')
        if kind == 'file':
            legacy = base / plan['transitFolder']
            require(not legacy.exists() and not legacy.is_symlink(), 'Alter Release-Transit existiert noch; keine parallele Dateiübergabe')
            log('Transit: Einzelne MKV ohne Extras wird direkt übergeben: ' + transit_name)
        if extras:
            # Only the transit uses corrected scene names. New srrDB NFOs have no local name.
            library = destination(series_root, event)
            sidecars = []
            for item in extras:
                if item['relative'] in duplicates:
                    continue
                rel = (Path(item['original']).relative_to(root) if 'original' in item
                       else Path(item['relative']))
                sidecars.append((rel, Path(item['snapshot']), item['sha256']))
            for canonical, names in duplicates.items():
                # Never patch a torrent, loose-file parent or reused historical path.
                update_source = (captured and not single and not getattr(args, 'replay', None)
                                 and source == str(root) and root.name == source_release
                                 and event.get('sonarr_download_client_type', '').lower()
                                 in {'sabnzbd', 'nzbget', 'usenet blackhole'})
                repair_duplicate_nfos(repairs, root, library, [nfos[name] for name in names],
                                      canonical, replacements[canonical], Path(by_name[canonical]['snapshot']),
                                      dry_run, update_source)
            if sidecars:
                publish_extras(library, sidecars, dry_run,
                               pack=plan['releaseType'] == 'SeasonPack' or len(plan['videos']) > 1)
        if recovered:
            # A local NFO conflict must not lock a recovery out of the next manual check.
            write_json(spool / ('recovery-plan.json' if dry_run else 'plan.json'), plan)
        log(f"PLAN OK: {plan['releaseType']}; {len(plan['videos'])} Videos; {len(extras)} Extras; Job={job}; Path={dest}")
        if dry_run:
            log('DRY RUN OK: Kein Video-Transit und kein Upload; Plan/Extras-Sicherung gespeichert.')
            return plan
        state = {'application': 'sonarr', 'release': plan['release'], 'transitFolder': plan['transitFolder'],
                 'transitKind': kind, 'transitName': transit_name,
                 'downloadId': download, 'path': str(dest), 'submittedAt': '', 'source': plan['root']}
        def status(value):
            state.update(status=value, updatedAt=now())
            write_json(state_path, state)
        status('preparing')
        if kind == 'directory':
            dest.mkdir(mode=0o755)
            dest.chmod(0o755)
        for item in plan['videos'] + extras:
            original = Path(item.get('imported') or item['snapshot'])
            target = dest if kind == 'file' else dest / item['relative']
            if kind == 'directory':
                target.parent.mkdir(parents=True, exist_ok=True)
                parent = target.parent
                while parent != dest:
                    parent.chmod(0o755)
                    parent = parent.parent
            if 'snapshot' in item:
                link_extra(original, target, item['sha256'])
            else:
                os.link(original, target)
                require(os.path.samefile(original, target), 'Hardlink-Verifizierung fehlgeschlagen')
        require_empty_upload_target(config, plan, aliases)
        # A failed or ambiguous POST must retain the verified library/transit pair.
        repairs.close()
        state['submittedAt'] = now()
        status('submitting')
        try:
            response = http_json(config['UPPOLLO_URL'], payload)
        except urllib.error.HTTPError as exc:
            status('http_error')
            raise ValueError(f'upPollo HTTP {exc.code}; Transit bleibt erhalten') from None
        except Exception:
            status('outcome_unknown')
            raise ValueError('upPollo-Antwort unklar; kein automatischer Wiederholungsversuch') from None
        if not isinstance(response, dict) or response.get('status') != 'queued':
            status('outcome_unknown')
            raise ValueError('upPollo hat queued nicht bestätigt; Transit bleibt erhalten')
        status('accepted_unverified')
        log('QUEUED: Ein Auftrag an upPollo übergeben. Transit bleibt bis zum geprüften Cleanup erhalten. Job=' + job)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--replay', type=Path)
    parser.add_argument('--no-extras-confirmed', action='store_true')
    parser.add_argument('--saved-extras-confirmed', action='store_true')
    parser.add_argument('--recovery', choices=['scan', 'refresh', 'list', 'dry-run', 'apply',
                                              'test-episodes', 'apply-episodes', 'ignore', 'nfos', 'restore', 'mode'])
    parser.add_argument('target', nargs='?', help='Auftrags-ID oder Wiederherstellungsmodus')
    parser.add_argument('--json', action='store_true', help='Maschinenlesbare Antwort für --recovery')
    args = parser.parse_args()
    if args.recovery:
        if args.replay or args.check or args.no_extras_confirmed or args.saved_extras_confirmed or args.dry_run:
            parser.error('Wiederherstellung separat ausführen. Für Probelauf --recovery dry-run JOB verwenden.')
        from pack_recovery import command
        return command(dict(os.environ), args, sys.modules[__name__])
    if args.target or args.json:
        parser.error('Auftrags-ID und --json benötigen --recovery.')
    require(not args.saved_extras_confirmed or args.replay, '--saved-extras-confirmed ist nur für Replay erlaubt')
    require(not (args.saved_extras_confirmed and args.no_extras_confirmed), 'Extras-Bestätigungen widersprechen sich')
    require(not args.no_extras_confirmed or args.replay, '--no-extras-confirmed ist nur für gezielte Replay-Aufträge erlaubt')
    event = json.loads(args.replay.read_text(encoding='utf-8-sig')) if args.replay else {k: v for k, v in os.environ.items() if k.startswith('sonarr_')}
    run(dict(os.environ), event, args)

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # HTTP errors may contain URLs; never print response bodies or request payloads.
        log('ERROR: ' + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__ + ': Verarbeitung abgebrochen'))
        sys.exit(1)

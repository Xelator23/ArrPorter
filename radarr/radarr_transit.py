"""Radarr transit inventory, target guard and conservative cleanup. Python stdlib only."""
import contextlib
import datetime as dt
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import urllib.parse
import urllib.request

GROUPS = {'snk', 'weebpinn', 'driftking'}
SUBS = {'.srt', '.vtt', '.idx', '.sub', '.ass', '.ssa', '.sup', '.ifo'}
DONE = {'cleaned', 'skipped_duplicate'}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def safe_rel(value):
    require(isinstance(value, str) and value and not any(ord(c) < 32 for c in value), 'Ungültiger Dateiname')
    p = PurePosixPath(value)
    require(not p.is_absolute() and '\\' not in value and all(x not in ('', '.', '..') and not x.startswith('.') for x in value.split('/')), 'Unsicherer relativer Pfad')
    return p

def exact(path, file=False):
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path and not path.is_symlink(), f'Pfad wird umgeleitet: {path}')
    if file:
        require(path.is_file(), f'Datei fehlt: {path}')
    return path

def contained(path, base):
    path = exact(path)
    require(path != base and path.is_relative_to(base), f'Pfad außerhalb der Basis: {path}')
    return path

def read(path):
    return json.loads(exact(path, True).read_text(encoding='utf-8'))

def write(path, obj):
    exact(path)
    tmp = path.with_name(path.name + '.new')
    with open(tmp, 'x', encoding='utf-8') as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)

@contextlib.contextmanager
def locked(path):
    import fcntl  # Linux container; pure planning helpers also work on Windows.
    exact(path)
    with open(path, 'a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield

def target_base(release):
    key = 'CLIENT_SPECIAL_BASE' if (os.environ.get('SPECIAL_GROUP') and release.upper().endswith('-' + os.environ['SPECIAL_GROUP'].upper())) else 'CLIENT_UPLOAD_BASE'
    default = '/data/torrents/special' if key == 'CLIENT_SPECIAL_BASE' else '/data/torrents/upload'
    return exact(os.environ.get(key) or default)

def candidates(s):
    base = target_base(s['release'])
    transit = Path(s['path'])
    require(base.is_dir() and base.parent != base, f'Zielbasis fehlt: {base}')
    require(not base.is_relative_to(transit.parent) and not transit.parent.is_relative_to(base), 'Ziel und Transit überlappen')
    if s['transitKind'] == 'file':
        return [base / transit.name, base / s['transitFolder'] / transit.name, base / transit.stem / transit.name]
    return [base / transit.name]

def guard(s):
    paths = candidates(s)
    base = target_base(s['release'])
    # Check entire possible destination directories, including old nested content.
    roots = {base / p.relative_to(base).parts[0] for p in paths}
    roots.add(base / s['transitFolder'])
    for alias in s.get('transitAliases', ()):
        old = safe_rel(alias)
        require(len(old.parts) == 1 and old.name.lower() == s['transitFolder'].lower(),
                'Ursprünglicher Ordner passt nicht zum Transit')
        roots.add(base / old.name)
    for path in roots:
        require(not path.exists() and not path.is_symlink(), f'Upload-Ziel existiert bereits: {path}')

def check_old_blackhole(base, s):
    """A new download ID and a corrected directory must not bypass an open import."""
    name = safe_rel(s['transitVideoName'])
    require(len(name.parts) == 1, 'Ungültiger Videoname')
    if name.stem.casefold() == s['transitFolder'].casefold():
        return
    for location in {base, target_base(s['release']), exact(os.environ.get('CLIENT_UPLOAD_BASE') or '/data/torrents/upload')}:
        for alias in (name.stem, name.name):
            if os.path.lexists(location / alias):
                raise ValueError('Blackhole: Alter Transit oder Upload unter dem Dateinamen vorhanden.')
    # Stale accepted jobs must also be checked when the directory was removed manually.
    for file in (base / '_state').glob('*.json'):
        if not re.fullmatch('[a-f0-9]{64}', file.stem) or file.stem == s['job']:
            continue
        previous = read(file)
        if (previous.get('source') == s['source']
                and previous.get('status') in {'preparing', 'submitting', 'accepted_unverified',
                                               'outcome_unknown', 'cleanup_started', 'duplicate_cleanup_started'}
                and (previous.get('transitVideoName') == name.name
                     or previous.get('release') in (name.stem, s['release']))):
            raise ValueError('Blackhole: Offene Übergabe für dieselbe Videodatei.')

def collapse(rel, folder):
    parts = list(safe_rel(rel).parts)
    while len(parts) > 1 and parts[0] == folder:
        parts.pop(0)
    return '/'.join(parts)

def check_nfo_candidates(manifest, folder, targets):
    """Reject unresolved candidates when srrDB could not identify a unique target."""
    parents = {safe_rel(name).parent for name in targets if name.lower().endswith('.nfo')}
    if not parents:
        return
    seen = {}
    for entry in manifest['files']:
        path = Path(entry['path'])
        if path.suffix.lower() != '.nfo':
            continue
        rel = collapse(path.relative_to(manifest['destination']).as_posix(), folder)
        parent = PurePosixPath(rel).parent
        if parent in parents:
            # plan() verified the manifest hashes. Report the first conflicting
            # pair without publishing the library path or assuming a winner.
            if parent in seen:
                previous = seen[parent]
                pair = dict(names=[Path(previous['path']).name, path.name],
                            identical=previous['sha256'] == entry['sha256'])
                raise ValueError(f'srrDB: Mehrdeutige NFO-Zuordnung unter {parent}. '
                                 f'Kandidaten: {json.dumps(pair, ensure_ascii=False)}')
            seen[parent] = entry

def plan(base, movie, video, name, folder, release, job, manifest, nfo='', extras_root=None):
    safe_rel(name); safe_rel(folder)
    require('/' not in name and '/' not in folder, 'Datei-/Ordnername enthält Pfad')
    require(re.fullmatch('[a-f0-9]{64}', job), 'Ungültige Job-ID')
    exact(base); exact(movie); exact(video, True)
    contained(video, movie)
    require(not base.is_relative_to(movie) and not movie.is_relative_to(base), 'Bibliothek und Transit überlappen')
    files = [dict(relative=name, source=str(video), kind='video', size=video.stat().st_size)]
    extras_root = exact(extras_root) if extras_root else movie
    require(manifest['destination'] == str(extras_root), 'Falsches Extras-Manifest')
    # Include every candidate even if an older hook preselected one by name.
    multiple = sum(Path(x['path']).suffix.lower() == '.nfo' for x in manifest['files']) > 1
    subtitle_folders = set()
    for item in manifest['files']:
        src = contained(Path(item['path']), extras_root)
        exact(src, True)
        require(digest(src) == item['sha256'], 'Extras wurden verändert')
        if str(src) != nfo and src.suffix.lower() not in SUBS and not (multiple and src.suffix.lower() == '.nfo'):
            continue
        rel = collapse(src.relative_to(extras_root).as_posix(), folder)
        if src.suffix.lower() in SUBS:
            parts = rel.split('/')
            if parts[0].lower() == 'subs':
                subtitle_folders.add(parts[0])
                require(len(subtitle_folders) == 1, 'Mehrdeutige Schreibweise des Untertitelordners Subs.')
                parts = parts[1:]
            rel = 'Subs/' + '/'.join(parts)
        files.append(dict(relative=rel, source=str(src), kind='extra', size=src.stat().st_size, sha256=item['sha256']))
    names = [x['relative'] for x in files]
    require(len(set(names)) == len(names), 'Namenskollision nach Ordner-Normalisierung')
    require(not any(a != b and b.startswith(a + '/') for a in names for b in names), 'Datei-/Ordnerkollision')
    prefix, sep, group = release.rpartition('-')
    direct = bool(prefix and sep and group.casefold() in GROUPS and name.lower().endswith('.mkv') and len(files) == 1)
    dest = base / (name if direct else folder)
    require(not dest.exists() and not dest.is_symlink(), f'Transit existiert bereits: {dest}')
    return dict(manifestVersion=1, status='preparing', path=str(dest), source=str(video), moviePath=str(movie),
                release=release, transitFolder=folder, transitVideoName=name, transitKind='file' if direct else 'directory',
                job=job, files=files, submittedAt='', updatedAt=now())

def stage_with_nfo_repair(base, s, manifest, event, originals, canonical, data):
    """Keep both candidate sets recoverable until library and Transit links are verified."""
    from nfo_repair import repair_nfos
    from radarr_extras import commit, source_scope

    dry = event['RT_DRY_RUN'] != 'false'
    movie = Path(s['moviePath'])
    preview = event.get('RADARR_EXTRAS_PREVIEW')
    source = Path(manifest['destination'])
    paths = {Path(item['source']).relative_to(source): item['sha256'] for item in originals}
    target = next(iter(paths)).with_name(safe_rel(canonical).name)
    if preview:
        download = Path(event['radarr_moviefile_sourcefolder'])
        require(manifest['source'] == str(download) and source_scope(download, event) == 'release'
                and download.resolve() == download, 'Download-NFOs gehören nicht eindeutig zum Release')
        for root in (movie, base, source):
            require(not root.is_relative_to(download) and not download.is_relative_to(root),
                    'Download und Arbeitsverzeichnis überlappen')
        for item in s['files']:
            if item['kind'] == 'extra':
                item['source'] = str(movie / Path(item['source']).relative_to(source))
    with contextlib.ExitStack() as edits, contextlib.ExitStack() as rollback:
        if preview and event.get('RT_SOURCE_KIND') in ('usenet', 'blackhole'):
            require(event.get('radarr_download_client_type', '').casefold() in
                    {'sabnzbd', 'nzbget', 'usenet blackhole', 'usenetblackhole'},
                    'Download-Client erlaubt keine NFO-Änderung')
            edits.enter_context(repair_nfos(download, {download / p: d for p, d in paths.items()},
                                            download / target, data, dry_run=dry, source=True))
        edits.enter_context(repair_nfos(movie, {movie / p: d for p, d in paths.items()},
                                        movie / target, data, dry_run=dry))
        if dry:
            return
        if preview:
            with contextlib.redirect_stdout(sys.stderr):
                commit(preview, movie, event['RADARR_EXTRAS_MANIFEST'], event['RT_VIDEO'], subtitle_rollback=rollback)
        updated = dict(manifest, destination=str(movie), files=[
            dict(path=item['source'], sha256=item['sha256']) for item in s['files'] if item['kind'] == 'extra'])
        stage(base, s, srrdb_nfos={canonical})
        write(Path(event['RADARR_EXTRAS_MANIFEST']), updated)
        rollback.pop_all()

def stage(base, s, *, srrdb_nfos=()):
    guard(s)
    dest = exact(s['path'])
    require(not dest.exists() and not dest.is_symlink(), 'Transit existiert bereits')
    require(Path(s['source']).stat().st_dev == base.stat().st_dev, 'Video und Transit liegen auf verschiedenen Dateisystemen')
    state = base / '_state' / (s['job'] + '.json')
    require(not state.exists(), 'Auftrag besitzt bereits einen Status')
    backup = base / '_events' / s['job'] / 'extras'
    exact(backup)
    for i, item in enumerate(s['files']):
        if item['kind'] == 'extra':
            backup.mkdir(parents=True, exist_ok=True)
            snap = backup / f'{i:04d}.extra'
            if item['relative'] in srrdb_nfos:
                # The verified NFO was atomically published in the movie folder.
                # Link that file, never the download or temporary preview.
                src = contained(exact(item['source'], True), exact(s['moviePath']))
                require(src.suffix.lower() == '.nfo', 'Ungültige Quelle für srrDB-NFO')
                os.link(src, snap)
                require(exact(snap, True).samefile(src), 'NFO-Hardlink nicht verifiziert')
            else:
                with open(item['source'], 'rb') as src, open(snap, 'xb') as out:
                    shutil.copyfileobj(src, out)
            require(digest(snap) == item['sha256'], 'Extras-Sicherung stimmt nicht überein')
            item['snapshot'] = str(snap)
    write(state, s)
    if s['transitKind'] == 'directory':
        dest.mkdir()
    for item in s['files']:
        target = dest if s['transitKind'] == 'file' else dest / item['relative']
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(item.get('snapshot', item['source']), target)

def inventory(base, s, partial=False):
    require(s.get('manifestVersion') == 1 and re.fullmatch('[a-f0-9]{64}', s.get('job', '')), 'Kein verifiziertes neues Dateimanifest; Altauftrag bleibt erhalten')
    require(s['transitKind'] in ('file', 'directory'), 'Ungültige Transitart')
    safe_rel(s['transitFolder']); safe_rel(s['transitVideoName'])
    require('/' not in s['transitFolder'] and '/' not in s['transitVideoName'], 'Ungültiger Transitname')
    dest = contained(Path(s['path']), base)
    require(dest.parent == base and dest.name == (s['transitVideoName'] if s['transitKind'] == 'file' else s['transitFolder']), 'Transitpfad passt nicht zum Manifest')
    require(s['files'] and (s['transitKind'] != 'file' or len(s['files']) == 1), 'Ungültige Dateiliste')
    expected = {}
    for item in s['files']:
        rel = str(safe_rel(item['relative']))
        path = dest if s['transitKind'] == 'file' else dest / rel
        require(path not in expected, 'Doppelte Manifestdatei')
        exact(path)
        if item['kind'] == 'video':
            src = contained(Path(item['source']), exact(s['moviePath']))
        else:
            require(item['kind'] == 'extra', 'Unbekannter Dateityp')
            src = contained(Path(item['snapshot']), base / '_events' / s['job'] / 'extras')
            require(digest(exact(src, True)) == item['sha256'], 'Extras-Sicherung verändert')
        exact(src, True)
        require(src.stat().st_size == item['size'], 'Sicherungs-/Bibliotheksgröße geändert')
        if path.exists():
            exact(path, True)
            require(path.stat().st_size == item['size'] and (os.path.samefile(src, path) or digest(src) == digest(path)), f'Transitinhalt verändert: {path}')
        else:
            require(partial, f'Transitdatei fehlt: {path}')
        expected[path] = src
    actual = set()
    if dest.exists():
        if s['transitKind'] == 'file':
            actual.add(exact(dest, True))
        else:
            require(dest.is_dir(), 'Transit ist kein Ordner')
            for root, dirs, names in os.walk(dest, followlinks=False):
                for name in dirs + names:
                    p = exact(Path(root) / name)
                    require(p.is_dir() or p.is_file(), 'Spezialdatei im Transit')
                    if p.is_file():
                        actual.add(p)
    require(actual <= expected.keys() and (partial or actual == expected.keys()), 'Unerwartete oder fehlende Transitdateien')
    return expected

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('HTTP-Weiterleitung wird nicht akzeptiert')

class Qbit:
    def __init__(self):
        self.url = os.environ['QBIT_URL'].rstrip('/')
        require(urllib.parse.urlparse(self.url).scheme in ('http', 'https'), 'Ungültige qBittorrent-URL')
        self.opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        data = urllib.parse.urlencode(dict(username=os.environ['QBIT_USER'], password=os.environ['QBIT_PASS'])).encode()
        require(self.get('/auth/login', data, False).strip() == 'Ok.', 'qBittorrent-Login fehlgeschlagen')

    def get(self, endpoint, data=None, decode=True):
        with self.opener.open(self.url + '/api/v2' + endpoint, data=data, timeout=30) as response:
            body = response.read().decode('utf-8')
        return json.loads(body) if decode else body

def free_transit(qbit, dest):
    torrents = qbit.get('/torrents/info')
    require(isinstance(torrents, list), 'Ungültige Torrentliste')
    for torrent in torrents:
        content = Path(torrent.get('content_path') or '/')
        save = Path(torrent.get('save_path') or '/')
        require(not content.is_relative_to(dest) and not save.is_relative_to(dest), 'qBittorrent verwendet den Transit')
        # With direct files, save_path alone can be the shared transit base.
        require(not dest.is_relative_to(save) or not save.is_relative_to(dest.parent), 'qBittorrent speichert im Transitbereich')
    return torrents

def verify_target(qbit, s, expected):
    options = candidates(s)
    torrents = free_transit(qbit, Path(s['path']))
    matches = []
    for t in torrents:
        content = Path(t.get('content_path') or '/')
        for root in options:
            acceptable = content == root or (s['transitKind'] == 'directory' and len(s['files']) == 1 and content == root / s['files'][0]['relative'])
            if acceptable:
                matches.append((t, root))
    # Multiple equivalent candidate paths for a direct file must not duplicate a match.
    matches = list({(t.get('hash'), str(root)): (t, root) for t, root in matches}.values())
    require(len(matches) == 1, 'Keine eindeutige Torrent-Zuordnung')
    t, root = matches[0]
    require(t.get('progress') == 1 and t.get('amount_left') == 0 and t.get('state') in {'uploading', 'stalledUP', 'forcedUP', 'queuedUP', 'pausedUP', 'stoppedUP'}, 'Zieltorrent fehlt, ist unvollständig oder wird geprüft/verschoben')
    h = t.get('hash', '')
    require(re.fullmatch('[a-fA-F0-9]{40}|[a-fA-F0-9]{64}', h), 'Ungültiger Torrent-Hash')
    files = qbit.get('/torrents/files?' + urllib.parse.urlencode({'hash': h}))
    require(isinstance(files, list) and files and all(f.get('progress') == 1 for f in files), 'Torrentdateien unvollständig')
    available = {}
    for f in files:
        p = exact(Path(t['save_path']) / str(safe_rel(f['name'])), True)
        require(p not in available, 'Doppelte Torrent-Dateizuordnung')
        available[p] = f['size']
    for item, src in zip(s['files'], expected.values()):
        target = root if s['transitKind'] == 'file' else root / item['relative']
        exact(target, True)
        require(available.get(target) == item['size'] == target.stat().st_size, 'Zieldatei nicht vollständig im Torrent nachgewiesen')
        require(os.path.samefile(src, target) or digest(src) == digest(target), f'Zieldateiinhalt weicht ab: {target}')
    return h

def supports_cleanup(s, job):
    """Legacy states have neither an embedded job ID nor a durable inventory."""
    if s.get('manifestVersion') is None:
        require(s.get('job') in (None, job), 'Falsche Job-Zuordnung')
        return False
    require(s.get('manifestVersion') == 1, 'Unbekannte Manifest-Version')
    require(s.get('job') == job, 'Falsche Job-Zuordnung')
    return True

def cleanup(base, job, apply=False, duplicate=False, qbit=None):
    require(re.fullmatch('[a-f0-9]{64}', job), 'Ungültige Job-ID')
    file = base / '_state' / (job + '.json')
    with locked(file.with_suffix('.lock')):
        s = read(file)
        require(supports_cleanup(s, job), 'Altstatus ohne dauerhaftes Dateimanifest: manuelle Prüfung erforderlich; keine Dateien verändert')
        if s['status'] in DONE:
            print('Bereits bereinigt.'); return
        pending = 'duplicate_cleanup_started' if duplicate else 'cleanup_started'
        require(s['status'] in ('accepted_unverified', pending), 'Status erlaubt keinen Cleanup')
        lock = hashlib.sha256(s['transitFolder'].encode()).hexdigest() + '.release.lock'
        with locked(base / '_state' / lock):
            for other in (base / '_state').glob('*.json'):
                if other != file:
                    obj = read(other)
                    require(obj.get('path') != s['path'] or obj.get('status') in (DONE | {'archived'}), 'Ein anderer offener Auftrag verwendet denselben Transit')
            expected = inventory(base, s, partial=s['status'] == pending)
            qbit = qbit or Qbit()
            free_transit(qbit, Path(s['path']))
            h = None if duplicate else verify_target(qbit, s, expected)
            print(('DUPE ' if duplicate else '') + f'CHECK OK: {s["release"]}; {len(expected)} Dateien verifiziert.')
            if not apply:
                print('Nichts gelöscht.'); return
            expected = inventory(base, s, partial=s['status'] == pending)
            free_transit(qbit, Path(s['path']))
            if not duplicate:
                require(verify_target(qbit, s, expected) == h, 'Torrent-Zuordnung geändert')
            s.update(status=pending, cleanupUpdatedAt=now())
            if h:
                s['targetTorrentHash'] = h
            write(file, s)
            for path in expected:
                if path.exists():
                    exact(path, True).unlink()
            dest = Path(s['path'])
            if s['transitKind'] == 'directory' and dest.exists():
                for root, dirs, names in os.walk(dest, topdown=False):
                    exact(root).rmdir()
            s.update(status='skipped_duplicate' if duplicate else 'cleaned', cleanupUpdatedAt=now())
            write(file, s)
            print(f'CLEANED: Nur verifizierten Transit entfernt: {dest}')

def epoch(value):
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()

def _logfmt_record(raw):
    """Read slog's quoted/bare values without accepting duplicate keys or junk."""
    line = raw.rstrip('\r\n')
    if not line or any(ord(char) < 32 and char != '\t' for char in line):
        raise ValueError('Malformed log record')
    fields, position = {}, 0
    decoder = json.JSONDecoder()
    while position < len(line):
        match = re.match(r'([A-Za-z_][A-Za-z0-9_]*)=', line[position:])
        if not match or match[1] in fields:
            raise ValueError('Malformed or duplicate log field')
        key = match[1]
        position += match.end()
        if position == len(line):
            raise ValueError('Missing log value')
        if line[position] == '"':
            value, consumed = decoder.raw_decode(line[position:])
            if not isinstance(value, str):
                raise ValueError('Invalid quoted log value')
            position += consumed
        else:
            match = re.match(r'[^\s"\\]+', line[position:])
            if not match:
                raise ValueError('Invalid bare log value')
            value = match[0]
            position += match.end()
        fields[key] = value
        if position < len(line):
            if line[position] not in ' \t':
                raise ValueError('Missing log field separator')
            position += len(line[position:]) - len(line[position:].lstrip(' \t'))
    if not {'time', 'level', 'msg'} <= fields.keys() or not re.fullmatch(r'\w+', fields['level']):
        raise ValueError('Incomplete log record')
    return fields


def _legacy_log_lines(lines, parse_time):
    # Structured records must never fall back to the uncorrelated old parser,
    # including when attributes precede msg instead of following it.
    for raw in lines:
        try:
            fields = _logfmt_record(raw)
            if not re.search(r'(?:Z|[+-]\d{2}:\d{2})$', fields['time']):
                raise ValueError('Timestamp without timezone')
            parse_time(fields['time'])
        except (ValueError, TypeError):
            if any(marker in raw for marker in ('New Upload:', 'upload started', 'tracker result', 'upload finished')):
                yield 'msg=<corrupt lifecycle record>\n'
            else:
                yield 'msg=<unrecognized log record>\n' if 'msg=' in raw else raw
            continue
        if fields.keys() - {'time', 'level', 'msg'}:
            yield 'msg=<structured log record>\n'
        else:
            yield raw


def _structured_dupe_attempts(lines, parse_time):
    """v1.22 proof: all declared trackers skipped this ID solely as a dupe.

    Source: upPollo v1.22.0 internal/upload/events.go and process.go.
    A generic outcome=skipped can also mean filtering or failed validation.
    Keep incomplete starts for the existing path-reuse/time-window checks.
    """
    attempts, active, seen = [], {}, {}
    orphaned_ids = set()
    lifecycle = {'upload started', 'tracker result', 'upload finished'}

    def invalidate(items):
        for attempt in items:
            attempt['unsafe'] = True

    for raw in lines:
        try:
            fields = _logfmt_record(raw)
            if not re.search(r'(?:Z|[+-]\d{2}:\d{2})$', fields['time']):
                raise ValueError('Timestamp without timezone')
            moment = parse_time(fields['time'])
        except (ValueError, TypeError):
            invalidate(active.values())
            # A damaged start/terminal may conceal ID or path reuse.
            if any(marker in raw for marker in ('New Upload:', *lifecycle)):
                invalidate(attempts)
            continue
        message = fields['msg']
        structured = bool(fields.keys() - {'time', 'level', 'msg'}) or message in lifecycle
        if not structured:
            # Never borrow uncorrelated legacy terminal records as proof.
            if message.startswith('New Upload: ') or message == 'Upload processed successfully' or message.startswith('Error during upload processing:'):
                invalidate(active.values())
            continue
        upload_id = fields.get('upload_id', '')
        identity_ok = bool(re.fullmatch(r'[0-9a-f]{8}', upload_id)) and fields.get('endpoint') == '/api/upload'
        if message.startswith('New Upload: '):
            path = message[len('New Upload: '):]
            unsafe = (not identity_ok or bool(active) or upload_id in seen or upload_id in orphaned_ids
                      or not path.startswith('/') or any(ord(char) < 32 for char in path))
            invalidate(active.values())
            invalidate(seen.get(upload_id, []))
            attempt = dict(path=path, start=fields['time'], startTime=moment,
                           finish=None, outcome='pending', unsafe=unsafe,
                           lastTime=moment, release=None, trackers=None, results=set())
            attempts.append(attempt)
            if identity_ok:
                seen.setdefault(upload_id, []).append(attempt)
                active[upload_id] = attempt
            continue
        if not identity_ok:
            invalidate(active.values())
            if message in lifecycle:
                invalidate(seen.get(upload_id, []))
            continue
        attempt = active.get(upload_id)
        if attempt is None:
            if message in lifecycle:
                # Missing start, a second terminal or reused ID is ambiguous.
                orphaned_ids.add(upload_id)
                invalidate(active.values())
                invalidate(seen.get(upload_id, []))
            # Background screenshots/CrowdNFO may continue after completion.
            continue
        if moment < attempt['lastTime']:
            attempt['unsafe'] = True
        attempt['lastTime'] = moment
        if message not in lifecycle:
            continue
        if 'error' in fields:
            attempt['unsafe'] = True
        if message == 'upload started':
            encoded = fields.get('trackers', '')
            trackers = encoded[1:-1].split(' ') if encoded.startswith('[') and encoded.endswith(']') else []
            release = fields.get('release', '')
            if (attempt['trackers'] is not None or not trackers
                    or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', name) for name in trackers)
                    or len(set(trackers)) != len(trackers)
                    or fields.get('path') != attempt['path'] or not release
                    or any(ord(char) < 32 for char in release)):
                attempt['unsafe'] = True
            attempt['trackers'] = set(trackers)
            attempt['release'] = release
        elif message == 'tracker result':
            tracker = fields.get('tracker')
            if (not attempt['trackers'] or tracker not in attempt['trackers']
                    or tracker in attempt['results'] or fields.get('release') != attempt['release']
                    or fields.get('outcome') != 'skipped' or fields.get('dupe') != 'true'
                    or fields.get('added_to_client') != 'false' or fields.get('reason') != 'dupe found'):
                attempt['unsafe'] = True
            attempt['results'].add(tracker)
        else:
            attempt['finish'] = fields['time']
            attempt['finishTime'] = moment
            attempt['outcome'] = 'other'
            if (not attempt['unsafe'] and fields.get('release') == attempt['release']
                    and fields.get('outcome') == 'skipped' and attempt['trackers']
                    and attempt['results'] == attempt['trackers']):
                attempt['outcome'] = 'duplicate'
            active.pop(upload_id)
    for attempt in attempts:
        if attempt['unsafe'] and attempt['outcome'] == 'duplicate':
            attempt['outcome'] = 'other'
    return attempts


def _legacy_dupe_events(lines):
    active = []
    results = []
    starts = []
    for line in lines:
        match = re.search(r'^time=(\S+).*? msg=("(?:[^"\\]|\\.)*")\s*$', line.strip())
        if not match:
            if line.strip() == 'msg=<corrupt lifecycle record>':
                # This may hide a later start for a previously completed path.
                results.clear()
            # Unknown/truncated log records during an upload prevent proof.
            for a in active:
                a['bad'] = True
            continue
        try:
            stamp, msg = epoch(match[1]), json.loads(match[2])
        except (ValueError, TypeError):
            for a in active:
                a['bad'] = True
            continue
        if msg.startswith('New Upload: '):
            for a in active:
                a['bad'] = True
            path = msg[len('New Upload: '):]
            starts.append((path, stamp))
            active.append(dict(path=path, start=stamp, bad=bool(active), found=False, skip=False))
        elif active:
            a = active[0]
            if msg.startswith('found dupe: '):
                a['found'] = True
            elif msg == 'RocketHD: skipped · dupe found':
                a['skip'] = True
            elif re.match(r'\w+: (?:uploaded|skipped|failed)', msg):
                a['bad'] = True
            if msg.startswith('Error during upload processing:') or msg == 'Upload processed successfully':
                if len(active) == 1 and not a['bad'] and a['found'] and a['skip'] and msg == 'Error during upload processing: all tracker uploads failed' and stamp >= a['start']:
                    results.append(dict(a, finish=stamp))
                active.pop(0)
    return results, starts

def dupe_events(lines):
    lines = list(lines)
    events, starts = _legacy_dupe_events(_legacy_log_lines(lines, epoch))
    for attempt in _structured_dupe_attempts(lines, epoch):
        starts.append((attempt['path'], attempt['startTime']))
        if attempt['outcome'] == 'duplicate':
            events.append(dict(path=attempt['path'], start=attempt['startTime'],
                               finish=attempt['finishTime']))
    return events, starts


def dupe_matches(s, events, starts, before):
    submitted, accepted = epoch(s['submittedAt']), epoch(s['updatedAt'])
    matched = [e for e in events if e['path'] == s['path'] and submitted <= e['start'] <= accepted + 5 and e['finish'] < before]
    relevant = [t for p, t in starts if p == s['path'] and t >= submitted]
    return len(matched) == 1 and len(relevant) == 1

def main():
    with contextlib.ExitStack() as locks:
        run(locks)

def run(locks):
    mode = sys.argv[1]
    base = exact(os.environ['TRANSIT_BASE'])
    if mode == 'prepare':
        e = os.environ
        preview = e.get('RADARR_EXTRAS_PREVIEW')
        movie = Path(e['RT_BASE'])
        manifest = read(e['RADARR_EXTRAS_MANIFEST'])
        s = plan(base, movie, Path(e['RT_VIDEO']), e['RT_VIDEO_NAME'], e['RT_FOLDER'], e['RT_RELEASE'], e['RT_JOB'], manifest, e.get('RT_NFO', ''), preview)
        s['downloadId'] = e['RT_HASH']
        if e.get('RT_SOURCE_KIND') == 'blackhole':
            check_old_blackhole(base, s)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
        from xrel_check import check as check_xrel
        from srrdb_check import check_release, store_nfo, usable_nfo
        report, corrections = check_xrel(s['release'], [item['relative'] for item in s['files']],
                                         enabled=e.get('XREL_CHECK', 'true'))
        print(report, file=sys.stderr)
        files = {corrections.get(item['relative'], item['relative']): item['source'] for item in s['files']}
        nfos = [item for item in s['files'] if item['relative'].lower().endswith('.nfo')]
        duplicates = {}
        if len(nfos) > 1:
            require(manifest.get('sourceScope') == 'release', 'srrDB: Mehrdeutige NFO-Quelle ohne bestätigten Release-Ordner.')
            require(len({Path(item['source']).parent for item in nfos}) == 1,
                    'srrDB: Mehrdeutige NFO-Zuordnung in unterschiedlichen Ordnern.')
        report, replacements, found = check_release(s['release'], s['transitFolder'], files,
                                                    enabled=e.get('SRRDB_CHECK', 'true'),
                                                    direct_candidate=s['transitKind'] == 'file', mkv_plan=corrections,
                                                    transit_plan=s,
                                                    **({'nfo_duplicates': duplicates} if len(nfos) > 1 else {}))
        require(found or e.get('RT_RELEASE_ORIGIN') != 'srrDB-CRC32',
                'srrDB: Bestätigter Suchtreffer bei der Abschlussprüfung nicht mehr verfügbar.')
        if s['transitFolder'] != e['RT_FOLDER'] or s['release'] != e['RT_RELEASE']:
            # Bash holds the original folder lock. Serialize all spellings
            # converging on the same srrDB folder before creating any links.
            names = {s['transitFolder'], e['RT_FOLDER'], e['RT_RELEASE']}
            for name in sorted(names - {e['RT_FOLDER']}):
                lock = hashlib.sha256(name.encode()).hexdigest() + '.release.lock'
                locks.enter_context(locked(base / '_state' / lock))
            s['transitAliases'] = sorted(names - {s['transitFolder']})
            for alias in s['transitAliases']:
                require(not os.path.lexists(base / alias), f'Transit existiert bereits: {base / alias}')
        if duplicates:
            canonical, = duplicates
            require(found and set(replacements) == {canonical} and usable_nfo(replacements[canonical])
                    and set(duplicates[canonical]) == {item['relative'] for item in nfos},
                    'srrDB: Keine eindeutige, brauchbare Original-NFO.')
            # Keep the physical directory, even when a doubled release folder
            # has been collapsed for Transit. Only the verified name changes.
            s['files'] = [item for item in s['files'] if item not in nfos]
            source = Path(nfos[0]['source']).with_name(safe_rel(canonical).name)
            s['files'].append(dict(relative=canonical, source=str(source), kind='extra'))
        else:
            check_nfo_candidates(manifest, e['RT_FOLDER'], {item['relative'] for item in nfos})
        print(report, file=sys.stderr)
        for item in s['files']:
            item['relative'] = corrections.get(item['relative'], item['relative'])
        s['transitVideoName'] = corrections.get(s['transitVideoName'], s['transitVideoName'])
        group = e.get('RT_REQUIRED_NFO_GROUP')
        if group and not any(usable_nfo(data) for data in replacements.values()):
            print(json.dumps({'skip': f'Keine brauchbare NFO für {group}'}))
            return
        items = {item['relative']: item for item in s['files']}
        for rel, data in replacements.items():
            imdb_ids = set(re.findall(rb'tt[0-9]{7,10}', data, re.I))
            imdb = e.get('radarr_movie_imdbid', '')
            require(not imdb_ids or not imdb or imdb_ids == {imdb.encode()}, 'Original-NFO-IMDb widerspricht Radarr')
            if rel not in items:
                root = Path(preview) if preview else movie
                src = contained(root / safe_rel(rel), root)
                require(not src.exists(), f'Konflikt mit vorhandener Datei: {src}')
                item = dict(relative=rel, source=str(src), kind='extra')
                s['files'].append(item)
                items[rel] = item
            items[rel].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        if replacements:
            s['transitKind'] = 'directory'
        elif not found and manifest.get('sourceScope') == 'shared' and len(s['files']) == 1 and not manifest['files']:
            s['transitKind'] = 'file'
            print('Transit: Direkte Einzeldatei geplant (keine Extras, keine srrDB-Vorgabe).', file=sys.stderr)
        dest = exact(base / (s['transitVideoName'] if s['transitKind'] == 'file' else s['transitFolder']))
        require(not dest.exists() and not dest.is_symlink(), f'Transit existiert bereits: {dest}')
        s['path'] = str(dest)
        guard(s)
        if duplicates:
            stage_with_nfo_repair(base, s, manifest, e, nfos, canonical, replacements[canonical])
        elif e['RT_DRY_RUN'] != 'true':
            for rel, data in replacements.items():
                src = exact(items[rel]['source'])
                src.parent.mkdir(parents=True, exist_ok=True)
                store_nfo(src, data)
            if replacements and not preview:
                entries = {entry['path']: entry for entry in manifest['files']}
                for rel in replacements:
                    item = items[rel]
                    entries[item['source']] = dict(path=item['source'], sha256=item['sha256'])
                manifest['files'] = list(entries.values())
                write(Path(e['RADARR_EXTRAS_MANIFEST']), manifest)
            if preview:
                from radarr_extras import commit, restore_download_nfo
                for rel, data in replacements.items():
                    restore_download_nfo(manifest, Path(items[rel]['source']), data, e)
                with contextlib.redirect_stdout(sys.stderr):
                    commit(preview, movie, e['RADARR_EXTRAS_MANIFEST'], e['RT_VIDEO'])
                for item in s['files']:
                    if item['kind'] == 'extra':
                        item['source'] = str(movie / Path(item['source']).relative_to(preview))
            stage(base, s, srrdb_nfos=replacements.keys())
        print(json.dumps(s))
    elif mode == 'guard':
        guard(read(base / '_state' / (sys.argv[2] + '.json')))
    elif mode == 'cleanup':
        cleanup(base, sys.argv[3], apply=sys.argv[2] == '--apply-confirmed')
    elif mode == 'duplicates':
        events, starts = dupe_events(sys.stdin)
        errors = found = manual = 0
        for file in (base / '_state').glob('*.json'):
            try:
                s = read(file)
                if s.get('status') not in ('accepted_unverified', 'duplicate_cleanup_started') or not s.get('submittedAt'):
                    continue
                if dupe_matches(s, events, starts, float(sys.argv[3])):
                    if not supports_cleanup(s, file.stem):
                        manual += 1
                        print(f'DUPE MANUELL: {file.stem} — {s.get("release", "")}: Altstatus ohne dauerhaftes Dateimanifest; keine Dateien verändert.')
                        continue
                    found += 1
                    cleanup(base, file.stem, apply=sys.argv[2] == '--apply', duplicate=True)
            except (OSError, ValueError, KeyError) as exc:
                errors += 1
                print(f'ERROR: {file.stem}: {exc}', file=sys.stderr)
        print(f'Dupe-Prüfung: {found} bestätigte prüfbare Aufträge; {manual} Altaufträge zur manuellen Prüfung; {errors} Fehler.')
        require(errors == 0, 'Dupe-Prüfung fehlgeschlagen')
    else:
        raise ValueError('Unbekannter Modus')

if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        sys.exit(1)

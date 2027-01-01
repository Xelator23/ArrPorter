"""Read bounded, public activity summaries. Never expose raw logs, events or paths."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from client_label import client_text, movie_metadata, library_id
from ui_srrdb import srrdb_reason


MAX_JOBS = 64  # Per service. Keep old jobs from turning a refresh into a full archive scan.
MAX_ENTRIES = 8192
MAX_RECORD = 256 * 1024
MAX_BYTES = 6 * 1024 * 1024
MAX_STATS = 512
JOB = re.compile(r'[a-f0-9]{64}')
STATUS = {
    'preparing': 'pending', 'submitting': 'pending', 'accepted_unverified': 'transit',
    'cleanup_started': 'transit', 'duplicate_cleanup_started': 'transit', 'dupe_cleanup_started': 'transit',
    'cleaned': 'cleaned', 'skipped_duplicate': 'duplicate', 'archived': 'skipped',
    'superseded': 'superseded', 'outcome_unknown': 'error', 'http_error': 'error',
}
CLIENTS = {'sabnzbd': 'Usenet', 'nzbget': 'Usenet', 'qbittorrent': 'Torrent',
           'usenet blackhole': 'Blackhole', 'usenetblackhole': 'Blackhole'}
SOURCES = {'usenet': 'Usenet', 'torrent': 'Torrent', 'blackhole': 'Blackhole'}
STAMP = r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ'


def _utc(value):
    if value is None:
        return None
    try:
        if isinstance(value, str):
            dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                return None
            dt = dt.astimezone(timezone.utc)
        else:
            dt = datetime.fromtimestamp(value, timezone.utc)
        return dt.strftime('%Y-%m-%dT%H:%M:%SZ')
    except (OSError, OverflowError, TypeError, ValueError):
        return None


def _text(value):
    if (isinstance(value, str) and 0 < len(value) <= 255 and value.isprintable()
            and not re.search(r'[/\\<>=?@]|(?:api[._ -]?key|password|token)\s*:', value, re.I)):
        return value.strip()
    return ''


def _title(release):
    name = re.split(r'[. _]+(?:(?:19|20)\d{2}|S\d{1,3}(?:E\d+)?|\d{3,4}p|german|bluray|web[-.]?dl)\b',
                    release.replace('_', ' '), maxsplit=1, flags=re.I)[0]
    return re.sub(r'[. ]+', ' ', name).strip(' -')


def _season_number(value):
    if isinstance(value, (str, int)) and re.fullmatch(r'[0-9]{1,3}', str(value)):
        return int(value)
    return None


def _episode_numbers(raw):
    # Sonarr supplies episode numbers separately from its internal episode IDs.
    if not isinstance(raw, (str, int)) or len(str(raw)) > 255:
        return []
    parts = re.split(r'[,|]', str(raw))
    if not all(re.fullmatch(r' *[0-9]{1,5} *', part) and int(part) > 0 for part in parts):
        return []
    return sorted({int(part) for part in parts})


def _series_info(event, plan, grab, release):
    """Describe the entire release, even if the latest callback was for just one file."""
    season = _season_number(event.get('sonarr_episodefile_seasonnumber'))
    if season is None:
        season = _season_number(event.get('sonarr_release_seasonnumber'))
    grabbed_season = _season_number(grab.get('sonarr_release_seasonnumber'))
    if season is None:
        season = grabbed_season
    elif grabbed_season is not None and grabbed_season != season:
        grab = {}
    types = (plan.get('releaseType'), event.get('sonarr_release_releasetype'), grab.get('sonarr_release_releasetype'))
    kind = next((t for t in types if t in ('SeasonPack', 'SingleEpisode', 'MultiEpisode')), None)
    # Older records may only have a release name. A season number alone proves no pack.
    release = release or _text(grab.get('sonarr_release_title'))
    tokens = re.findall(r'(?<![a-z0-9])S([0-9]{1,3})(?:[. _-]?E([0-9]{1,5}))?(?![a-z0-9])',
                        release, re.I)
    episode = ''
    if len(tokens) == 1 and season in (None, int(tokens[0][0])):
        season, episode = int(tokens[0][0]), tokens[0][1]
    info = {'season': season, 'releaseType': kind}
    if kind == 'SeasonPack':
        return info
    numbers = (_episode_numbers(event.get('sonarr_episodefile_episodenumbers'))
               or _episode_numbers(event.get('sonarr_release_episodenumbers'))
               or _episode_numbers(grab.get('sonarr_release_episodenumbers')))
    if not numbers and episode and not re.search(r'E[0-9]+(?:[. _+-]+E[0-9]|[-+][0-9])', release, re.I):
        numbers = _episode_numbers(episode)
    if numbers and not (kind == 'MultiEpisode' and len(numbers) == 1):
        info['episodeNumbers'] = numbers
    return info


def _directory(path):
    try:
        return (path.is_absolute() and path.parent != path and path.is_dir()
                and path.resolve(strict=True) == path and os.access(path, os.R_OK | os.X_OK))
    except (OSError, RuntimeError, ValueError):
        return False


def _transit_root(base, state):
    """Derive only a direct child of the configured base, also for older states."""
    raw = state.get('path')
    kind = state.get('transitKind', 'directory')
    if not isinstance(raw, str) or kind not in ('file', 'directory'):
        raise ValueError
    name = Path(raw).name
    if (not name or name.startswith(('.', '_')) or not name.isprintable()
            or '\\' in name or raw != str(base / name)):
        raise ValueError
    field = 'transitVideoName' if kind == 'file' else 'transitFolder'
    if state.get('transitName', name) != name or state.get(field, name) != name:
        raise ValueError
    return base / name, kind


def _relative_parts(item):
    rel = item.get('relative')
    if not isinstance(rel, str) or len(rel) > 1024 or not rel.isprintable() or '\\' in rel:
        raise ValueError
    parts = rel.split('/')
    if len(parts) > 12 or any(not p or p.startswith('.') or Path(p).anchor for p in parts):
        raise ValueError
    return parts


class _Reader:
    def __init__(self, watch=None):
        self.watch = watch
        self.budget = MAX_BYTES
        self.stats = MAX_STATS
        self.truncated = False
        self.active = {}

    def read(self, path, tail=0, head=0):
        """Read only regular files in place. Never parse truncated JSON or a partial first log line."""
        try:
            if self.budget <= 0:
                self.truncated = True
                return ''
            if not path.is_file() or path.resolve(strict=True) != path:
                return ''
            flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
            with os.fdopen(os.open(path, flags), 'rb') as stream:
                meta = os.fstat(stream.fileno())
                if not stat.S_ISREG(meta.st_mode):
                    return ''
                # Appending to an existing log does not touch the parent directory.
                if self.watch and (tail or path.parent.name == '_state'):
                    self.watch(path, meta)
                limit = min(tail or MAX_RECORD, self.budget)
                initial = b''
                if meta.st_size > limit:
                    if not tail:
                        self.truncated = True
                        return ''
                    if head and self.budget > limit:
                        # The Radarr hook emits its identity in the first four lines.
                        lines = stream.read(min(head, self.budget - limit)).split(b'\n', 4)
                        initial = b''.join(line + b'\n' for line in lines[:-1])
                    stream.seek(-limit, os.SEEK_END)
                raw = stream.read(limit)
                self.budget -= len(raw) + len(initial)
                if meta.st_size > limit:
                    raw = raw.partition(b'\n')[2]
                return (initial + raw).decode('utf-8', errors='replace')
        except PermissionError:
            self.truncated = True
            return ''
        except (OSError, RuntimeError, ValueError):
            return ''

    def record(self, path):
        raw = self.read(path)
        if raw:
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    return obj
            except (ValueError, RecursionError):
                pass
        return {}

    def candidates(self, base):
        latest = {}
        for folder, suffix in (('_state', '.json'), ('_logs', '.log'), ('_events', '')):
            root = base / folder
            if not _directory(root):
                continue
            try:
                with os.scandir(root) as entries:
                    for idx, item in enumerate(entries):
                        if idx >= MAX_ENTRIES:
                            self.truncated = True
                            break
                        job = item.name.removesuffix(suffix)
                        if not JOB.fullmatch(job) or item.name != job + suffix:
                            continue
                        try:
                            meta = item.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if (stat.S_ISREG if suffix else stat.S_ISDIR)(meta.st_mode):
                            latest[job] = max(meta.st_mtime, latest.get(job, 0))
            except OSError:
                self.truncated = True
        self.truncated |= len(latest) > MAX_JOBS
        return sorted(latest.items(), key=lambda pair: pair[1], reverse=True)[:MAX_JOBS]

    def _stat(self, path, *, directory=False):
        if self.stats <= 0:
            self.truncated = True
            raise ValueError
        self.stats -= 1
        meta = path.lstat()
        if not (stat.S_ISDIR if directory else stat.S_ISREG)(meta.st_mode):
            raise ValueError  # Includes symlinks, even dangling ones.
        if not os.access(path, os.R_OK | os.X_OK if directory else os.R_OK):
            raise PermissionError
        if self.watch and directory:
            self.watch(path, meta)
        return meta

    def _present(self, root, kind, items):
        """Only inspect manifest entries in transit, never the download or library."""
        if kind == 'file':
            if len(items) != 1 or _relative_parts(items[0]) != [root.name]:
                raise ValueError
            return 1, self._stat(root).st_size
        paths = [root.joinpath(*_relative_parts(item)) for item in items]
        if len(set(paths)) != len(paths):
            raise ValueError
        self._stat(root, directory=True)
        checked = {root}
        count = size = 0
        for path in paths:
            try:
                parent = root
                for part in path.relative_to(root).parts[:-1]:
                    parent = parent / part
                    if parent not in checked:
                        self._stat(parent, directory=True)
                        checked.add(parent)
                size += self._stat(path).st_size
                count += 1
            except FileNotFoundError:
                continue  # Cleanup may already have removed some files.
        return count, size

    def inventory(self, base, state, plan, row):
        if row['status'] == 'superseded':
            return
        items = state.get('files')
        if 'files' not in state and isinstance(plan.get('videos'), list) and isinstance(plan.get('extras', []), list):
            items = plan['videos'] + plan.get('extras', [])
        valid = isinstance(items, list) and bool(items) and all(isinstance(item, dict) for item in items)
        if row['status'] != 'transit':
            # Stored sizes are historical information only.
            if valid:
                row['files'] = len(items)
                sizes = [item.get('size') for item in items]
                if all(type(size) is int and 0 <= size < 2**63 for size in sizes):
                    row['sizeBytes'] = sum(sizes)
            return
        try:
            root, kind = _transit_root(base, state)
            if not valid:
                raise ValueError
            count, size = self._present(root, kind, items)
        except FileNotFoundError:
            count = 0
        except (OSError, ValueError, RuntimeError):
            row['status'] = 'unverified'
            return
        if not count:
            row['status'] = 'absent'
            return
        # A retry may reuse a previous job's path. Only one job owns its inventory.
        order = (row['submittedAt'] or row['updatedAt'] or '', row['updatedAt'] or '', row['job'])
        if root in self.active:
            previous, other = self.active[root]
            if previous >= order:
                row['status'] = 'superseded'
                return
            other.update(status='superseded', files=None, sizeBytes=None)
            other.pop('partial', None)
        self.active[root] = (order, row)
        row.update(files=count, sizeBytes=size)
        if count < len(items):
            row['partial'] = True


def _cleanup(reader, path):
    lines = reader.read(path, tail=65536).splitlines()
    for i in reversed(range(len(lines))):
        line = lines[i]
        match = re.search(r'(' + STAMP + r') Fertig: .*?; (\d{1,9}) Fehler; Modus=--(?:apply|check)\s*$', line)
        if match:
            return _utc(match[1]), 'error' if int(match[2]) else 'ok'
        failed = re.match(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ Cleanup-Lauf fehlgeschlagen', line)
        if failed:
            # The worker prefix uses local time, not necessarily the timezone of the UI.
            if i and ' (Exit ' in line:
                previous = re.search(r'(' + STAMP + r') Fertig: ', lines[i - 1])
                if previous:
                    return _utc(previous[1]), 'error'
            return None, 'error'
    return None, 'unknown'


def _movie_label(line):
    try:
        fields = json.loads(line.removeprefix('Film-Metadaten: '))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(fields, dict):
        return {}
    movie = movie_metadata(fields.get('title'), fields.get('year'), fields.get('release'))
    if movie_id := library_id(fields.get('movieId')):
        movie['movieId'] = movie_id
        movie['tmdbId'] = library_id(fields.get('tmdbId'))
    return movie


def _legacy_release(line):
    """Only take the release field from a known log message, never its free-text suffix."""
    for pattern in (r'xREL: Release-Eintrag "([^"]+)" gefunden;',
                    r'xREL: Kein Eintrag für (.+)\. Weiter mit lokalen Prüfungen\.$',
                    r'srrDB: Kein Eintrag für (.+)\. Übergabe mit lokalen Prüfungen\.$'):
        match = re.match(pattern, line)
        if match and re.search(r'\b(?:\d{3,4}p|german|bluray|web[-.]?dl)\b', match[1], re.I):
            return movie_metadata(release=match[1]).get('release', '')
    return ''


def _log_fields(log, job, service):
    source, release, status = 'Unbekannt', '', 'pending'
    movie, cause = {}, ''
    client = client_type = ''
    previous_source = None
    same_job = False
    expect_name = False
    for line in log.split('\n'):
        line = re.sub('^' + STAMP + ' ', '', line.removesuffix('\r'))
        if expect_name and line.startswith('Client-Name: '):
            client = client_text(line.removeprefix('Client-Name: '))
        expect_name = False
        if line.startswith('START:'):
            # Before v1.1.0 a repeated Radarr invocation could exit before logging its client.
            previous_source = (source, client, client_type) if same_job and client_type else None
            same_job = line.endswith(', Job=' + job)
            source, release, status = 'Unbekannt', '', 'pending'
            movie, cause = {}, ''
            client = client_type = ''
        elif line.startswith('Quelle: '):
            kind, _, raw_type = line[8:].partition('; Client-Typ: ')
            source = SOURCES.get(kind.split(';', 1)[0], 'Unbekannt')
            client, client_type = '', client_text(raw_type)
            expect_name = bool(client_type)
        elif service == 'radarr' and same_job and line.startswith('Film-Metadaten: '):
            movie = _movie_label(line)
            release = movie.pop('release', '')
        elif service == 'radarr' and same_job and line.startswith('Release-Name: '):
            release = movie_metadata(release=line[len('Release-Name: '):]).get('release', release)
        elif service == 'radarr' and same_job and not release and line.startswith(('xREL: ', 'srrDB: ')):
            release = _legacy_release(line)
        elif line.startswith('Prüfung OK: Release='):
            release = _text(line.partition('Release=')[2].partition('; Video=')[0]) or release
        elif service == 'radarr' and line.startswith('SKIP: Gesperrter Tracker:'):
            status, cause = 'skipped', line
        elif line.startswith(('SKIP: Gesperrt', 'ERROR: FILTER:', 'Wiederherstellung angehalten:')):
            status, cause = 'blocked', line
        elif line.startswith('ERROR:'):
            # Bash's ERR trap prints the line number after the actual diagnostic.
            if status != 'error' or not line.startswith('ERROR: Abbruch in Zeile '):
                cause = line
            status = 'error'
        elif line.startswith('DRY RUN OK:'):
            status, cause = 'tested', ''
        elif line.startswith(('SKIP:', 'EXTRAS OK:')):
            if same_job and previous_source and not client_type and line.startswith('SKIP: Vorgang bereits angelegt.'):
                source, client, client_type = previous_source
            status, cause = 'skipped', line
    return source, release, status, client, client_type, movie, cause


BLACKHOLE_ERRORS = {
    'Offene Übergabe für dieselbe Videodatei.': 'Früherer Auftrag offen',
    'Alter Transit oder Upload unter dem Dateinamen vorhanden.': 'Früherer Pfad belegt',
    'Mehrere Release-Namen für denselben Download.': 'Release-Name mehrdeutig',
    'Kein vollständiger Release-Name zum MKV-Kurznamen gefunden.': 'Release-Name fehlt',
    'Unerwartete Radarr-Antwort.': 'Radarr-Antwort unvollständig',
    'Radarr-Abfrage fehlgeschlagen.': 'Radarr nicht erreichbar',
    'Warteschlange nicht vollständig prüfbar.': 'Warteschlange zu groß',
    'Unsicherer Release-Name.': 'Release-Name ungültig',
}


def _job_reason(service, status, cause, state):
    """Keep raw logs private and prefer the final state over earlier diagnostics."""
    if status == 'error' and not state and cause.startswith('ERROR: srrDB:'):
        if reason := srrdb_reason(cause):
            return reason[0], reason[1] + '\nKeine Übergabe an upPollo.'
        if cause.startswith('ERROR: srrDB: Lokale Untertitelprüfung fehlgeschlagen: '):
            return ('Untertitel lokal nicht prüfbar', 'Die lokale Untertitelprüfung ist fehlgeschlagen. '
                    'Prüfe die Dateien auf Beschädigungen und die Zuordnung der IDX- und SUB-Dateien.')
        return ('srrDB · Unbekannter Fehler', 'Die srrDB-Meldung lässt sich nicht sicher anzeigen. '
                'Prüfe die Zeile „ERROR: srrDB“ im lokalen Auftragsprotokoll auf dem Server.')
    if service != 'radarr':
        return None
    if state:
        if state.get('status') == 'outcome_unknown':
            return 'Übergabe unklar', 'Die Antwort von upPollo fehlt. Prüfe dort den Auftrag vor einem erneuten Versuch.'
        if state.get('status') == 'http_error':
            return 'upPollo hat abgelehnt', 'upPollo meldete einen HTTP-Fehler. Prüfe das Auftragsprotokoll.'
        return None
    if status == 'skipped' and cause.startswith('SKIP: Gesperrter Tracker:'):
        return ('Quelltracker ausgeschlossen', 'Der Quelltracker steht auf deiner Sperrliste. '
                'ArrPorter hat diesen Import übersprungen. Es gab keine Übergabe an upPollo und es folgt kein automatischer Neuversuch.')
    if status == 'skipped' and cause.startswith(('SKIP: Keine brauchbare NFO', 'SKIP: Keine eindeutige, brauchbare NFO')):
        return 'NFO fehlt oder ist unklar', 'Diese Release-Gruppe erfordert eine eindeutig zugeordnete, brauchbare NFO.'
    if status == 'skipped' and cause.startswith('SKIP: Keine erlaubte Auflösung'):
        return 'Auflösung nicht erkannt', 'ArrPorter konnte keine zugelassene Auflösung erkennen.'
    if status == 'blocked':
        for marker, label in (('Usenet-Indexer', 'Usenet-Indexer'), ('Name', 'Release-Name'),
                              ('Gruppe', 'Release-Gruppe'), ('Tag', 'Tag'), ('Auflösung', 'Auflösung')):
            if re.match(r'SKIP: Gesperrter? ' + marker + ':', cause):
                return label + ' gesperrt', 'Der Radarr-Filter für ' + label + ' hat die Übergabe an upPollo verhindert.'
        return 'Filter aktiv', 'Ein Filter hat die Übergabe angehalten. Prüfe das Auftragsprotokoll.'
    if status != 'error':
        return None
    if cause.startswith('ERROR: Blackhole: '):
        error = cause.removeprefix('ERROR: Blackhole: ')
        if error in BLACKHOLE_ERRORS:
            return BLACKHOLE_ERRORS[error], error + ' Keine neue Übergabe an upPollo.'
    if cause.startswith('ERROR: xREL:'):
        code = re.search(r'\(HTTP ([1-5]\d\d)\)', cause)
        if code:
            return ('xREL · HTTP ' + code[1], 'xREL hat die Anfrage mit HTTP ' + code[1] +
                    ' beantwortet. Die Prüfung ist fehlgeschlagen. Es gab keine Übergabe an upPollo.')
        return 'xREL · Prüfung fehlgeschlagen', 'Die Prüfung mit xREL ist fehlgeschlagen. Details stehen im Protokoll.'
    return 'Verarbeitung abgebrochen', 'ArrPorter konnte den Auftrag nicht abschließen. Prüfe das Auftragsprotokoll.'


def _job(reader, service, base, job, mtime):
    folder = base / '_events' / job
    state = reader.record(base / '_state' / (job + '.json'))
    log = reader.read(base / '_logs' / (job + '.log'), tail=16384, head=4096 if service == 'radarr' else 0)
    event = plan = grab = {}
    if service == 'sonarr' and _directory(folder):
        if reader.watch:
            reader.watch(folder)
        event = reader.record(folder / 'latest-event.json') or reader.record(folder / 'grab.json')
        plan = reader.record(folder / 'plan.json') or reader.record(folder / 'recovery-plan.json')
    if not (state or event or plan or log):
        return None
    if state.get('job', job) != job or state.get('application', service) != service:
        return None
    source, release, status, client, client_type, movie, cause = _log_fields(log, job, service)
    if service == 'sonarr':
        client = client_text(event.get('sonarr_download_client'))
        client_type = client_text(event.get('sonarr_download_client_type'))
        kind = plan.get('releaseType') or event.get('sonarr_release_releasetype')
        need_grab = (not client or not client_type or not kind or kind == 'Unknown'
                     or not event.get('sonarr_episodefile_seasonnumber')
                     or (kind != 'SeasonPack' and not event.get('sonarr_episodefile_episodenumbers')))
        if need_grab and event.get('sonarr_eventtype') == 'Download':
            candidate = reader.record(folder / 'grab.json')
            grab_client = client_text(candidate.get('sonarr_download_client'))
            grab_type = client_text(candidate.get('sonarr_download_client_type'))
            if (candidate.get('sonarr_eventtype') == 'Grab'
                    and all(event.get(field) and event[field] == candidate.get(field)
                            for field in ('sonarr_series_id', 'sonarr_download_id'))
                    and (not client_type or client_type.casefold() == grab_type.casefold())
                    and (not client or client.casefold() == grab_client.casefold())):
                client = client or grab_client
                client_type = client_type or grab_type
                grab = candidate
        source = CLIENTS.get(client_type.lower(), 'Unbekannt')
    if state:
        status = STATUS.get(_text(state.get('status')), 'error')
    release = (_text(state.get('release')) or _text(plan.get('release'))
               or _text(event.get('sonarr_release_title')) or release)
    title = movie.get('title') or _text(event.get('sonarr_series_title')) or _title(release)
    if not title:
        title = 'Titel unbekannt · ' + job[:12] if service == 'radarr' else 'Serie'
    updated = next((stamp for key in ('archivedAt', 'cleanupUpdatedAt', 'updatedAt')
                    if (stamp := _utc(state.get(key)))), None)
    row = dict(job=job, service=service, title=title, release=release, source=source,
               client=client, clientType=client_type,
               status=status, updatedAt=updated or _utc(mtime), submittedAt=_utc(state.get('submittedAt')),
               files=None, sizeBytes=None, season=None)
    if service == 'radarr':
        # Older successful imports can have a TMDB ID in Radarr's movie folder name.
        # Keep the actual library path private. No matching by title or release group.
        external = movie.get('tmdbId')
        if not external and isinstance(state.get('moviePath'), str):
            folder_id = re.search(r'[\[{]tmdbid-([1-9][0-9]{0,9})[\]}]$', state['moviePath'], re.I)
            if folder_id:
                external = int(folder_id[1])
        if movie.get('movieId') or external:
            row['_library'] = (movie.get('movieId'), external)
        if movie.get('year'):
            row['year'] = movie['year']
        if not movie and not state and status in ('skipped', 'blocked', 'error'):
            row['legacyMovie'] = True
    else:
        row.update(_series_info(event, plan, grab, release))
        if library_id(event.get('sonarr_series_id')) or library_id(event.get('sonarr_series_tvdbid')):
            row['_library'] = (library_id(event.get('sonarr_series_id')), library_id(event.get('sonarr_series_tvdbid')))
    reason = _job_reason(service, status, cause, state)
    if reason:
        row['issue'], row['message'] = reason
    reader.inventory(base, state, plan, row)
    return row


def snapshot(bases: dict[str, Path], *, watch=None) -> dict:
    jobs, services = [], {}
    truncated = False
    for identifier in dict.fromkeys(('radarr', 'sonarr', *bases)):
        service = identifier.partition('-')[0]
        base = Path(bases.get(identifier) or '.')
        # Stamp before reading so a change during the scan triggers another refresh.
        if watch and identifier in bases:
            watch(base)
        available = _directory(base)
        summary = services[identifier] = dict(available=available, latestAt=None, cleanupAt=None, cleanupStatus='unknown')
        if not available:
            continue
        reader = _Reader(watch)
        if watch:
            for name in ('_state', '_logs', '_events'):
                watch(base / name)
        summary['cleanupAt'], summary['cleanupStatus'] = _cleanup(reader, base / '_logs' / 'cleanup.log')
        for job, mtime in reader.candidates(base):
            row = _job(reader, service, base, job, mtime)
            if row:
                row['instance'] = identifier
                jobs.append(row)
                summary['latestAt'] = max(row['updatedAt'] or '', summary['latestAt'] or '') or None
        truncated |= reader.truncated
    jobs.sort(key=lambda row: row['updatedAt'] or '', reverse=True)
    return dict(jobs=jobs, services=services, truncated=truncated)

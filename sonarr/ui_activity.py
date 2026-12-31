"""Read bounded, public activity summaries. Never expose raw logs, events or paths."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from client_label import client_text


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

    def read(self, path, tail=0):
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
                if meta.st_size > limit:
                    if not tail:
                        self.truncated = True
                        return ''
                    stream.seek(-limit, os.SEEK_END)
                raw = stream.read(limit)
                self.budget -= len(raw)
                if meta.st_size > limit:
                    raw = raw.partition(b'\n')[2]
                return raw.decode('utf-8', errors='replace')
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


def _log_fields(log, job):
    source, release, status = 'Unbekannt', '', 'pending'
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
            client = client_type = ''
        elif line.startswith('Quelle: '):
            kind, _, raw_type = line[8:].partition('; Client-Typ: ')
            source = SOURCES.get(kind.split(';', 1)[0], 'Unbekannt')
            client, client_type = '', client_text(raw_type)
            expect_name = bool(client_type)
        elif line.startswith('Prüfung OK: Release='):
            release = _text(line.partition('Release=')[2].partition('; Video=')[0])
        elif line.startswith(('SKIP: Gesperrt', 'ERROR: FILTER:', 'Wiederherstellung angehalten:')):
            status = 'blocked'
        elif line.startswith('ERROR:'):
            status = 'error'
        elif line.startswith('DRY RUN OK:'):
            status = 'tested'
        elif line.startswith(('SKIP:', 'EXTRAS OK:')):
            if same_job and previous_source and not client_type and line.startswith('SKIP: Vorgang bereits angelegt.'):
                source, client, client_type = previous_source
            status = 'skipped'
    return source, release, status, client, client_type


def _job(reader, service, base, job, mtime):
    folder = base / '_events' / job
    state = reader.record(base / '_state' / (job + '.json'))
    log = reader.read(base / '_logs' / (job + '.log'), tail=16384)
    event = plan = {}
    if service == 'sonarr' and _directory(folder):
        if reader.watch:
            reader.watch(folder)
        event = reader.record(folder / 'latest-event.json') or reader.record(folder / 'grab.json')
        plan = reader.record(folder / 'plan.json') or reader.record(folder / 'recovery-plan.json')
    if not (state or event or plan or log):
        return None
    if state.get('job', job) != job or state.get('application', service) != service:
        return None
    source, release, status, client, client_type = _log_fields(log, job)
    if service == 'sonarr':
        client = client_text(event.get('sonarr_download_client'))
        client_type = client_text(event.get('sonarr_download_client_type'))
        if (not client or not client_type) and event.get('sonarr_eventtype') == 'Download':
            grab = reader.record(folder / 'grab.json')
            grab_client = client_text(grab.get('sonarr_download_client'))
            grab_type = client_text(grab.get('sonarr_download_client_type'))
            if (all(event.get(field) and event[field] == grab.get(field)
                    for field in ('sonarr_series_id', 'sonarr_download_id'))
                    and (not client_type or client_type.casefold() == grab_type.casefold())
                    and (not client or client.casefold() == grab_client.casefold())):
                client = client or grab_client
                client_type = client_type or grab_type
        source = CLIENTS.get(client_type.lower(), 'Unbekannt')
    if state:
        status = STATUS.get(_text(state.get('status')), 'error')
    release = (_text(state.get('release')) or _text(plan.get('release'))
               or _text(event.get('sonarr_release_title')) or release)
    title = _text(event.get('sonarr_series_title')) or _title(release) or ('Film' if service == 'radarr' else 'Serie')
    season = str(event.get('sonarr_episodefile_seasonnumber') or event.get('sonarr_release_seasonnumber') or '')
    updated = next((stamp for key in ('archivedAt', 'cleanupUpdatedAt', 'updatedAt')
                    if (stamp := _utc(state.get(key)))), None)
    row = dict(job=job, service=service, title=title, release=release, source=source,
               client=client, clientType=client_type,
               status=status, updatedAt=updated or _utc(mtime), submittedAt=_utc(state.get('submittedAt')),
               files=None, sizeBytes=None, season=int(season) if re.fullmatch('[0-9]{1,3}', season) else None)
    reader.inventory(base, state, plan, row)
    return row


def snapshot(bases: dict[str, Path], *, watch=None) -> dict:
    jobs, services = [], {}
    truncated = False
    for service in ('radarr', 'sonarr'):
        base = Path(bases.get(service) or '.')
        # Stamp before reading so a change during the scan triggers another refresh.
        if watch and service in bases:
            watch(base)
        available = _directory(base)
        summary = services[service] = dict(available=available, latestAt=None, cleanupAt=None, cleanupStatus='unknown')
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
                jobs.append(row)
                summary['latestAt'] = max(row['updatedAt'] or '', summary['latestAt'] or '') or None
        truncated |= reader.truncated
    jobs.sort(key=lambda row: row['updatedAt'] or '', reverse=True)
    return dict(jobs=jobs, services=services, truncated=truncated)

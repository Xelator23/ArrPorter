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
    'outcome_unknown': 'error', 'http_error': 'error',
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


class _Reader:
    def __init__(self):
        self.budget = MAX_BYTES
        self.stats = MAX_STATS
        self.truncated = False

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

    def inventory(self, base, state, plan, status):
        items = state.get('files')
        if not isinstance(items, list):
            if not isinstance(plan.get('videos'), list) or not isinstance(plan.get('extras', []), list):
                return None, None
            items = plan['videos'] + plan.get('extras', [])
        count = len(items)
        if not count or not all(isinstance(item, dict) for item in items):
            return None, None
        sizes = [item.get('size') for item in items]
        if all(type(size) is int and 0 <= size < 2**63 for size in sizes):
            return count, sum(sizes)
        # Sonarr plans carry relative names. Never stat library paths, snapshots or download folders.
        if status != 'transit' or count > self.stats:
            return count, None
        name = state.get('transitName') or state.get('transitFolder')
        if not _text(name) or name.startswith('.') or name.startswith('_'):
            return count, None
        root = base / name
        if state.get('path') != str(root):
            return count, None
        self.stats -= count
        paths = set()
        size = 0
        try:
            for item in items:
                rel = item.get('relative')
                if not isinstance(rel, str) or len(rel) > 1024 or len(rel.split('/')) > 12:
                    return count, None
                if any(not _text(part) or part.startswith('.') for part in rel.split('/')):
                    return count, None
                path = root if state.get('transitKind') == 'file' else root / rel
                if path in paths or path.resolve(strict=True) != path:
                    return count, None
                paths.add(path)
                meta = path.lstat()
                if not stat.S_ISREG(meta.st_mode):
                    return count, None
                size += meta.st_size
            return count, size
        except (OSError, ValueError, RuntimeError):
            return count, None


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


def _log_fields(log):
    source, release, status = 'Unbekannt', '', 'pending'
    client = client_type = ''
    expect_name = False
    for line in log.split('\n'):
        line = re.sub('^' + STAMP + ' ', '', line.removesuffix('\r'))
        if expect_name and line.startswith('Client-Name: '):
            client = client_text(line.removeprefix('Client-Name: '))
        expect_name = False
        if line.startswith('START:'):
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
            status = 'skipped'
    return source, release, status, client, client_type


def _job(reader, service, base, job, mtime):
    folder = base / '_events' / job
    state = reader.record(base / '_state' / (job + '.json'))
    log = reader.read(base / '_logs' / (job + '.log'), tail=16384)
    event = plan = {}
    if service == 'sonarr' and _directory(folder):
        event = reader.record(folder / 'latest-event.json') or reader.record(folder / 'grab.json')
        plan = reader.record(folder / 'plan.json') or reader.record(folder / 'recovery-plan.json')
    if not (state or event or plan or log):
        return None
    if state.get('job', job) != job or state.get('application', service) != service:
        return None
    source, release, status, client, client_type = _log_fields(log)
    if service == 'sonarr':
        client = client_text(event.get('sonarr_download_client'))
        client_type = client_text(event.get('sonarr_download_client_type'))
        source = CLIENTS.get(client_type.lower(), 'Unbekannt')
    if state:
        status = STATUS.get(_text(state.get('status')), 'error')
    release = (_text(state.get('release')) or _text(plan.get('release'))
               or _text(event.get('sonarr_release_title')) or release)
    title = _text(event.get('sonarr_series_title')) or _title(release) or ('Film' if service == 'radarr' else 'Serie')
    season = str(event.get('sonarr_episodefile_seasonnumber') or event.get('sonarr_release_seasonnumber') or '')
    files, size = reader.inventory(base, state, plan, status)
    updated = next((stamp for key in ('archivedAt', 'cleanupUpdatedAt', 'updatedAt')
                    if (stamp := _utc(state.get(key)))), None)
    return dict(job=job, service=service, title=title, release=release, source=source,
                client=client, clientType=client_type,
                status=status, updatedAt=updated or _utc(mtime), submittedAt=_utc(state.get('submittedAt')),
                files=files, sizeBytes=size, season=int(season) if re.fullmatch('[0-9]{1,3}', season) else None)


def snapshot(bases: dict[str, Path]) -> dict:
    jobs, services = [], {}
    truncated = False
    for service in ('radarr', 'sonarr'):
        base = Path(bases.get(service) or '.')
        available = _directory(base)
        summary = services[service] = dict(available=available, latestAt=None, cleanupAt=None, cleanupStatus='unknown')
        if not available:
            continue
        reader = _Reader()
        summary['cleanupAt'], summary['cleanupStatus'] = _cleanup(reader, base / '_logs' / 'cleanup.log')
        for job, mtime in reader.candidates(base):
            row = _job(reader, service, base, job, mtime)
            if row:
                jobs.append(row)
                summary['latestAt'] = max(row['updatedAt'] or '', summary['latestAt'] or '') or None
        truncated |= reader.truncated
    jobs.sort(key=lambda row: row['updatedAt'] or '', reverse=True)
    return dict(jobs=jobs, services=services, truncated=truncated)

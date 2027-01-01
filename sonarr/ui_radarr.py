"""Read-only title lookup for old Radarr logs that stopped before recording a name."""
import hashlib
import http.client
import json
import subprocess
import threading
import time
from urllib.parse import urlsplit

from client_label import movie_metadata


LIMIT = 8 * 1024 * 1024
QUERY = '/api/v3/history?page=1&pageSize=200&sortKey=date&sortDirection=descending&includeMovie=true'


def _read(url, key):
    endpoint = urlsplit(url)
    if (endpoint.scheme not in ('http', 'https') or not endpoint.hostname or endpoint.username is not None
            or endpoint.query or endpoint.fragment or not key or not key.isascii() or not key.isprintable()):
        return []
    # Connect only to the configured Radarr. Never forward its key through a redirect.
    client = http.client.HTTPSConnection if endpoint.scheme == 'https' else http.client.HTTPConnection
    conn = client(endpoint.hostname, endpoint.port, timeout=3)
    try:
        conn.request('GET', endpoint.path.rstrip('/') + QUERY, headers={'X-Api-Key': key, 'Accept': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            return []
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return []
        data = json.loads(raw)
        records = data.get('records') if isinstance(data, dict) else None
        return records if isinstance(records, list) and len(records) <= 200 else []
    finally:
        conn.close()


def _index(records, *, include_ids=False):
    """Reproduce the hook's ID using the exact imported path. Never match by time or title."""
    titles = {}
    for record in records:
        if not isinstance(record, dict) or record.get('eventType') != 'downloadFolderImported':
            continue
        movie, details = record.get('movie'), record.get('data')
        if not isinstance(movie, dict) or not isinstance(details, dict):
            continue
        download = record.get('downloadId')
        path = details.get('importedPath') or details.get('ImportedPath')
        if (not isinstance(download, str) or not download or not download.isprintable()
                or not isinstance(path, str) or not path.startswith('/') or not path.isprintable()):
            continue
        job = hashlib.sha256(f'{download.lower()}\n{path}\n'.encode()).hexdigest()
        info = movie_metadata(movie.get('title'), movie.get('year'))
        movie_id = movie.get('id')
        if not info or type(movie_id) is not int or movie_id <= 0 or record.get('movieId') != movie_id:
            continue
        if include_ids:
            info['movieId'] = movie_id
            info['tmdbId'] = movie.get('tmdbId') if type(movie.get('tmdbId')) is int else None
        identity = (movie_id, info)
        if titles.setdefault(job, identity) != identity:
            titles[job] = None
    return {job: item[1] for job, item in titles.items() if item}


class MovieHistory:
    """Cache only validated movie labels. An unavailable Radarr must not hide a local job."""
    def __init__(self):
        self.lock = threading.Lock()
        self.version = None
        self.expires = 0
        self.titles = {}

    def apply(self, jobs, config, credentials):
        missing = [row for row in jobs if row['service'] == 'radarr' and row.pop('legacyMovie', False)]
        if not missing:
            return
        try:
            meta = config.lstat()
            version = (config, meta.st_dev, meta.st_ino, meta.st_mtime_ns, meta.st_size)
        except OSError:
            return
        with self.lock:
            if self.version != version:
                self.version, self.expires, self.titles = version, 0, {}
            if time.monotonic() >= self.expires:
                try:
                    url, key = credentials()
                    self.titles = _index(_read(url, key)) if url and key else {}
                except (ValueError, RuntimeError, OSError, http.client.HTTPException, subprocess.SubprocessError):
                    pass
                self.expires = time.monotonic() + 900
            for row in missing:
                if label := self.titles.get(row['job']):
                    row.update(label, titleFromHistory=True)

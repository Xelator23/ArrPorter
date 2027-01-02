"""Read local library labels and posters without blocking the dashboard on the Arr APIs."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
from http.cookies import SimpleCookie, CookieError
import json
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import urlsplit, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from client_label import library_id, movie_metadata
import ui_radarr
import uppollo_connection_test

ERRORS = (OSError, ValueError, RecursionError, http.client.HTTPException, CookieError)
MAX_IMAGE = 3 * 1024 * 1024
CACHE_BYTES = 32 * 1024 * 1024
SERVICES = {'sonarr': 'Sonarr', 'radarr': 'Radarr', 'qbit': 'qBittorrent', 'uppollo': 'upPollo'}


class AccessDenied(ValueError):
    """Distinguish rejected credentials from transient network failures."""


def _endpoint(url):
    if not isinstance(url, str) or not re.fullmatch(r'[!-~]{1,2048}', url) or any(c in url for c in r'\?#@'):
        raise ValueError
    endpoint = urlsplit(url)
    if (endpoint.scheme not in ('http', 'https') or not endpoint.hostname or endpoint.port == 0
            or not re.fullmatch(r'[A-Za-z0-9._:-]+', endpoint.hostname)
            or not re.fullmatch(r'(?:[A-Za-z0-9._~/+-]|%[0-9a-fA-F]{2})*', endpoint.path)
            or set(endpoint.path.split('/')) & {'.', '..'}):
        raise ValueError
    return endpoint


def _request(url, path, headers, data=None, limit=2 * 1024 * 1024):
    # No proxies or redirects. Only constant API paths and validated IDs/file names.
    endpoint = _endpoint(url)
    client = http.client.HTTPSConnection if endpoint.scheme == 'https' else http.client.HTTPConnection
    conn = client(endpoint.hostname, endpoint.port, timeout=3)
    try:
        conn.request('GET' if data is None else 'POST', endpoint.path.rstrip('/') + path,
                     body=data, headers=headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise AccessDenied
        if response.status not in (200, 204):
            raise ValueError
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError
        return body, response.headers
    finally:
        conn.close()


def _json(url, key, path):
    if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,512}', key):
        raise ValueError
    raw, _ = _request(url, '/api/v3/' + path, {'X-Api-Key': key, 'Accept': 'application/json'})
    return json.loads(raw)


def _qbit(fields):
    url = fields.get('QBIT_URL')
    endpoint = _endpoint(url)
    username, password = fields.get('QBIT_USER'), fields.get('QBIT_PASS')
    if not username or not password:
        raise ValueError
    form = urlencode({'username': username, 'password': password}).encode('ascii')
    headers = {'Referer': f'{endpoint.scheme}://{endpoint.netloc}/',
               'Content-Type': 'application/x-www-form-urlencoded'}
    reply, info = _request(url, '/api/v2/auth/login', headers, form, 4096)
    if reply.strip() == b'Fails.':
        raise AccessDenied
    cookies = SimpleCookie()
    for header in info.get_all('Set-Cookie', []):
        cookies.load(header)
    # qBittorrent can send a custom cookie name. Check the authenticated API too.
    if reply.strip() not in (b'Ok.', b'') or not cookies:
        raise ValueError
    headers = dict(headers, Cookie='; '.join(f'{k}={v.coded_value}' for k, v in cookies.items()))
    try:
        version, _ = _request(url, '/api/v2/app/version', headers, limit=128)
        if not re.fullmatch(rb'v?[0-9]+\.[0-9]+[A-Za-z0-9+._-]*', version.strip()):
            raise ValueError
    finally:
        try:
            _request(url, '/api/v2/auth/logout', headers, b'', 4096)
        except ERRORS:
            pass


def _uppollo_request(endpoint, payload):
    status, body = uppollo_connection_test.request(endpoint, payload)
    # A manual test also sends a control request without a key, where 401 is expected.
    if payload.get('APIKey') and status in (401, 403):
        raise AccessDenied
    return status, body


def probe_connection(service, fields):
    """Check a saved service without submitting media or deliberately failing authentication."""
    if service == 'uppollo':
        url = fields.get('UPPOLLO_URL')
        _endpoint(url)
        endpoint = uppollo_connection_test.endpoint(url)
        status, body = _uppollo_request(endpoint, {'APIKey': fields['API_KEY']})
        if not uppollo_connection_test.accepted(status, body):
            raise ValueError
    elif service == 'qbit':
        _qbit(fields)
    elif service in ('radarr', 'sonarr'):
        status = _json(fields.get(service.upper() + '_URL'), fields.get(service.upper() + '_API_KEY'),
                       'system/status')
        if (not isinstance(status, dict) or status.get('appName') != SERVICES[service]
                or not isinstance(status.get('version'), str) or not status['version'].strip()):
            raise ValueError
    else:
        raise ValueError


def test_connection(service, fields):
    """Probe only this connection. Never reflect a service response or secret in an error."""
    if service not in SERVICES:
        raise ValueError('Unbekannter Dienst.')
    name = SERVICES[service]
    try:
        if service == 'uppollo':
            _endpoint(fields.get('UPPOLLO_URL'))
            message = uppollo_connection_test.check_connection(fields, send=_uppollo_request)
            if 'HINWEIS' in message:
                return 'upPollo erreichbar. Der Server akzeptiert auch Aufrufe ohne Schlüssel. Kein Upload.'
            return 'upPollo erreichbar. API-Schlüssel bestätigt. Kein Upload.'
        probe_connection(service, fields)
    except AccessDenied:
        raise AccessDenied(f'{name} hat den Zugriff verweigert. Zugangsdaten prüfen.') from None
    except ERRORS:
        raise ValueError(f'{name} konnte die Verbindung nicht bestätigen. Adresse und Zugangsdaten prüfen.') from None
    return f'{name} ist erreichbar. Verbindung bestätigt.'


def _poster(images, internal):
    # Do not proxy third-party artwork URLs or arbitrary URLs from the JSON.
    if not isinstance(images, list):
        return None
    for image in images:
        if not isinstance(image, dict) or image.get('coverType') != 'poster':
            continue
        address = image.get('url')
        if not isinstance(address, str) or not address.startswith('/'):
            continue
        filename = re.fullmatch(rf'(?:/[\w.-]+)*/mediacover/{internal}/([a-z0-9_-]{{1,80}}\.(?:jpe?g|png|webp))',
                                address.partition('?')[0], re.I)
        if filename:
            return filename[1]
    return None


def _library_title(label, key):
    """Do not publish reflected credentials, even when sent in a title field."""
    return label and key not in label['title']


LANGUAGES = {'de': (4, ('de', 'deu', 'ger', 'german', 'deutsch')),
             'en': (1, ('en', 'eng', 'english', 'englisch'))}


def _matches(language, value):
    if isinstance(value, dict):
        value = value.get('name') or value.get('isoCode') or value.get('id')
    number, names = LANGUAGES[language]
    return ((type(value) is int and value == number) or
            (isinstance(value, str) and value.lower().replace('_', '-').split('-')[0] in names))


def _preferred(url, key, service, data, language):
    """Only use explicit language information. Unlabelled aliases are not translations."""
    if language == 'original':
        return data.get('originalTitle')
    if language not in LANGUAGES:
        return None
    for field in ('translations', 'alternateTitles'):
        values = data.get(field)
        if not isinstance(values, list):
            continue
        candidates = {item['title'] for item in values if isinstance(item, dict)
                      and item.get('seasonNumber') is None and _matches(language, item.get('language'))
                      and isinstance(item.get('title'), str) and item['title'].strip()}
        if candidates:
            return candidates.pop() if len(candidates) == 1 else None
    if _matches(language, data.get('originalLanguage')) and data.get('originalTitle'):
        return data['originalTitle']
    # Radarr typically offers translations through its language-specific movie endpoint.
    tmdb = library_id(data.get('tmdbId'))
    if service == 'radarr' and tmdb:
        try:
            result = _json(url, key, f'movie?tmdbId={tmdb}&languageId={LANGUAGES[language][0]}')
            if (isinstance(result, list) and len(result) == 1 and isinstance(result[0], dict)
                    and library_id(result[0].get('id')) == library_id(data['id'])
                    and library_id(result[0].get('tmdbId')) == tmdb):
                return result[0].get('title')
        except ERRORS:
            pass
    return None


def _lookup(url, key, service, local, external, season, language='library'):
    field = 'tmdbId' if service == 'radarr' else 'tvdbId'
    path = 'movie' if service == 'radarr' else 'series'
    path += f'/{local}' if local else f'?{field}={external}'
    if service == 'sonarr':
        path += ('?' if local else '&') + 'includeSeasonImages=true'
    data = _json(url, key, path)
    if not local:
        if not isinstance(data, list) or len(data) != 1:
            return None
        data = data[0]
    if not isinstance(data, dict):
        return None
    internal = library_id(data.get('id'))
    if (not internal or (local and internal != local)
            or (external and library_id(data.get(field)) != external)):
        return None
    label = movie_metadata(data.get('title'), data.get('year'))
    if not _library_title(label, key):
        return None
    preferred = movie_metadata(_preferred(url, key, service, data, language))
    if _library_title(preferred, key):
        label.update(preferred)
    posters = []
    if service == 'sonarr' and type(season) is int and isinstance(data.get('seasons'), list):
        seasons = [item for item in data['seasons'] if isinstance(item, dict)
                   and type(item.get('seasonNumber')) is int and item['seasonNumber'] == season]
        if len(seasons) == 1 and (poster := _poster(seasons[0].get('images'), internal)):
            posters.append(poster)
    # Both Arr applications expose the local series/movie poster on this fixed endpoint.
    # Ask for the smaller image before falling back to the original.
    images = data.get('images')
    if isinstance(images, list) and any(isinstance(i, dict) and i.get('coverType') == 'poster' for i in images):
        regular = _poster(images, internal)
        if regular in (None, 'poster.jpg'):
            posters.append('poster-500.jpg')
        posters.append(regular or 'poster.jpg')
    return label, tuple(f'/api/v3/mediacover/{internal}/{name}' for name in dict.fromkeys(posters))


def _image(url, key, paths):
    for path in paths:
        try:
            body, _ = _request(url, path, {'X-Api-Key': key}, limit=MAX_IMAGE)
        except ERRORS:
            continue
        if body.startswith(b'\xff\xd8\xff'):
            return body, 'image/jpeg'
        if body.startswith(b'\x89PNG\r\n\x1a\n'):
            return body, 'image/png'
        if body.startswith(b'RIFF') and body[8:12] == b'WEBP':
            return body, 'image/webp'
    return None


def _connection(instance, service, connections):
    fields = connections.get(instance) or {}
    url, key = fields.get(service.upper() + '_URL'), fields.get(service.upper() + '_API_KEY')
    if not url or not key or not isinstance(url, str) or not isinstance(key, str):
        return None
    try:
        _endpoint(url)
    except ValueError:
        return None
    if not re.fullmatch(r'[!-~]{1,512}', key):
        return None
    # Invalidate both metadata and poster access immediately after a config change.
    return (instance, service, hashlib.sha256((url + '\0' + key).encode()).digest()), url, key


class Media:
    """Instance-specific, expiring metadata and image caches. Only visible jobs have routes."""
    def __init__(self):
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='library')
        self._pending = set()
        self._cache = OrderedDict()
        self._routes = {}
        self._images = OrderedDict()
        self._image_bytes = 0
        self._downloads = threading.BoundedSemaphore(4)
        self.revision = 0

    def _load(self, cache_key, url, key):
        scope, identity = cache_key
        result = None
        try:
            if identity is None:
                result = ui_radarr._index(ui_radarr._read(url, key), include_ids=True)
            else:
                result = _lookup(url, key, scope[1], *identity)
        except ERRORS:
            pass
        finally:
            with self._lock:
                self._pending.discard(cache_key)
                self._cache[cache_key] = time.monotonic() + (900 if result is not None else 60), result
                self._cache.move_to_end(cache_key)
                # Leave room for one history index per instance plus the dashboard rows.
                if len(self._cache) > 32 * 65:
                    self._cache.popitem(last=False)
                self.revision += 1

    def _cached(self, scope, url, key, identity):
        cache_key = scope, identity
        if cache_key in self._cache:
            expiry, data = self._cache[cache_key]
            if expiry > time.monotonic():
                self._cache.move_to_end(cache_key)
                return data
        if cache_key not in self._pending and len(self._pending) < 32:
            self._pending.add(cache_key)
            self._executor.submit(self._load, cache_key, url, key)
        return None

    def enrich(self, rows, connections):
        routes = {}
        with self._lock:
            for row in rows:
                row.pop('legacyMovie', None)
                local, external = row.pop('_library', (None, None))
                service, job = row['service'], row['job']
                instance = row.get('instance', service)
                config = _connection(instance, service, connections)
                if not config:
                    continue
                scope, url, key = config
                if service == 'radarr' and not (local or external):
                    # Pre-upgrade jobs: exact hash of download ID and imported path, no fuzzy matching.
                    history = self._cached(scope, url, key, None)
                    if not history or job not in history:
                        continue
                    fields = history[job]
                    local, external = fields['movieId'], fields['tmdbId']
                    if _library_title(fields, key):
                        row.update(movie_metadata(fields.get('title'), fields.get('year')), titleFromHistory=True)
                local, external = library_id(local), library_id(external)
                if not (local or external):
                    continue
                language = connections[instance].get('TITLE_LANGUAGE', 'library')
                entry = self._cached(scope, url, key, (local, external, row.get('season'), language))
                if entry:
                    label, paths = entry
                    row.update(label, titleFromLibrary=True)
                    row.pop('titleFromHistory', None)
                    if paths:
                        row['cover'] = True
                        routes[instance, job] = (scope, paths)
            self._routes = routes

    def cover(self, instance, job, connections):
        with self._lock:
            route = self._routes.get((instance, job))
            if not route:
                return None
            scope, paths = route
            config = _connection(instance, scope[1], connections)
            if not config or config[0] != scope:
                return None
            now = time.monotonic()
            if route in self._images and self._images[route][0] > now:
                self._images.move_to_end(route)
                return self._images[route][1]
        if not self._downloads.acquire(timeout=4):
            return None
        try:
            with self._lock:
                if self._routes.get((instance, job)) != route:
                    return None
                if route in self._images and self._images[route][0] > time.monotonic():
                    return self._images[route][1]
            image = _image(config[1], config[2], paths)
        finally:
            self._downloads.release()
        with self._lock:
            if self._routes.get((instance, job)) != route:
                return None
            old = self._images.pop(route, (None, None))[1]
            self._image_bytes += (len(image[0]) if image else 0) - (len(old[0]) if old else 0)
            self._images[route] = now + (1800 if image else 60), image
            while self._image_bytes > CACHE_BYTES or len(self._images) > 512:
                _, (_, removed) = self._images.popitem(last=False)
                if removed:
                    self._image_bytes -= len(removed[0])
        return image

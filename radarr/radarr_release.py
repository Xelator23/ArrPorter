"""Resolve Radarr Blackhole imports without confusing a scene filename with a release."""
import http.client
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request

_FIELDS = ('radarr_moviefile_scenename', 'radarr_release_title', 'radarr_download_client_release_title',
           'radarr_download_title')
_QUALITY = re.compile(r'[. _-](?:\d{3,4}[pi]|bluray|bdrip|web[-.]?dl|webrip|dvdrip)(?=[. _-])', re.I)
_AMBIGUOUS = 'Blackhole: Mehrere Release-Namen für denselben Download.'
_UNKNOWN = 'Blackhole: Kein vollständiger Release-Name zum MKV-Kurznamen gefunden.'


def _safe(value):
    return (isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable()
            and value == value.strip() and not value.startswith('.') and not re.search(r'[/\\]', value))


def full_release(value):
    """Require a group after the quality token. group-short_1080p is only a stem."""
    return bool(_safe(value) and (quality := _QUALITY.search(value))
                and re.search(r'-(?!DL(?:[._-]|$))[A-Za-z0-9][A-Za-z0-9._-]{0,40}$',
                              value[quality.end():], re.I))


def _name(value):
    if not value:
        return ''
    if not _safe(value):
        raise ValueError('Blackhole: Unsicherer Release-Name.')
    return re.sub(r'\.(mkv|mp4)$', '', value, flags=re.I)


def _unique(values):
    result = {}
    for value in values:
        name = _name(value)
        if full_release(name):
            result.setdefault(name.casefold(), name)
    if len(result) > 1:
        raise ValueError(_AMBIGUOUS)
    return next(iter(result.values()), '')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _radarr(event, endpoint):
    base = event['RADARR_URL'].rstrip('/')
    if urllib.parse.urlsplit(base).scheme not in ('http', 'https'):
        raise ValueError('Blackhole: Ungültige Radarr-Adresse.')
    req = urllib.request.Request(base + '/api/v3/' + endpoint,
                                 headers={'X-Api-Key': event['RADARR_API_KEY']})
    try:
        # Keep the Radarr key on the configured instance even on redirects.
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=10) as stream:
            body = stream.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise ValueError()
        return json.loads(body)
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        raise ValueError('Blackhole: Radarr-Abfrage fehlgeschlagen.') from None


def _from_radarr(event, read):
    movie = event.get('radarr_movie_id', '')
    if not (event.get('RADARR_URL') and event.get('RADARR_API_KEY') and re.fullmatch('[1-9][0-9]*', movie)):
        return ''
    identifier = event['radarr_download_id'].casefold()
    client = event.get('radarr_download_client', '')
    names = []

    def collect(records, field):
        if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
            raise ValueError('Blackhole: Unerwartete Radarr-Antwort.')
        for row in records:
            if not identifier or str(row.get('downloadId') or '').casefold() != identifier:
                continue
            if row.get('movieId') not in (None, 0) and str(row['movieId']) != movie:
                continue
            if client and row.get('downloadClient') and row['downloadClient'] != client:
                continue
            names.append(row.get(field))

    # Unmatched queue items may still have no movieId during manual import.
    # History retains the download ID after the queue entry disappears.
    collect(read(event, 'history/movie?movieId=' + movie), 'sourceTitle')
    if not _unique(names):
        total = None
        for page in range(1, 6):
            queue = read(event, f'queue?includeUnknownMovieItems=true&page={page}&pageSize=100')
            if (not isinstance(queue, dict) or type(queue.get('totalRecords')) is not int
                    or queue['totalRecords'] < 0 or total not in (None, queue['totalRecords'])
                    or queue.get('page', page) != page or not isinstance(queue.get('records'), list)
                    or len(queue['records']) != min(100, queue['totalRecords'] - (page - 1) * 100)):
                raise ValueError('Blackhole: Unerwartete Radarr-Antwort.')
            total = queue['totalRecords']
            collect(queue['records'], 'title')
            if page * 100 >= total:
                break
        else:
            raise ValueError('Blackhole: Warteschlange nicht vollständig prüfbar.')
    return _unique(names)


def _group(event, video, stem):
    for key in ('radarr_moviefile_releasegroup', 'radarr_release_releasegroup'):
        group = event.get(key)
        if group and group.casefold() not in ('unknown', 'nogroup'):
            return group
    # Radarr's renamed library file often ends in "[codec]-GROUP.mkv".
    suffix = re.search(r'\]-([\w.-]+)$', video.stem)
    if suffix:
        return suffix[1]
    prefix = re.fullmatch(r'([A-Za-z0-9]{2,20})-[\w.-]+[._-]\d{3,4}[pi]', stem, re.I)
    return prefix[1] if prefix else ''


def resolve(event, scope, *, read=_radarr, lookup=None):
    original = Path(event['radarr_moviefile_sourcepath'])
    folder = Path(event['radarr_moviefile_sourcefolder'])
    video = Path(event['radarr_moviefile_path'])
    if (scope not in ('release', 'shared', 'unknown') or original.parent != folder
            or not original.is_absolute() or folder.parent == folder):
        raise ValueError('Blackhole: Originalvideo liegt nicht eindeutig im Downloadordner.')
    metadata = [event.get(k) for k in _FIELDS if event.get(k)]
    name = _unique(metadata)
    if name:
        return name, 'Radarr'
    if scope != 'shared' and full_release(folder.name):
        return folder.name, 'Downloadordner'
    if full_release(original.stem):
        return original.stem, 'Dateiname'
    name = _from_radarr(event, read)
    if name:
        return name, 'Radarr-API'
    if event.get('SRRDB_CHECK', 'true') == 'true' and original.suffix.lower() == '.mkv':
        if lookup is None:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
            from srrdb_lookup import find_release as lookup
        name = lookup(event.get('radarr_movie_title'), event.get('radarr_movie_year'),
                      _group(event, video, original.stem), video)
        if name:
            if not _safe(name):
                raise ValueError('srrDB: Unsicherer Release-Name im Suchergebnis.')
            return name, 'srrDB-CRC32'
    # Preserve ordinary loose downloads without a scene entry. Never send
    # just a short group/filename identifier in place of the release.
    legacy = _name(metadata[0]) if metadata else ''
    if not legacy or (scope != 'release' and legacy.casefold() == folder.name.casefold()):
        legacy = folder.name if scope == 'release' else original.stem
    if re.fullmatch(r'[\w]+-[\w.-]+[._-]\d{3,4}[pi]', original.stem, re.I):
        raise ValueError(_UNKNOWN)
    return legacy, 'Lokaler Name'


if __name__ == '__main__':
    try:
        release, origin = resolve(os.environ, sys.argv[1])
        print('Blackhole: Release ermittelt über ' + origin + '.', file=sys.stderr)
        print(json.dumps({'name': release, 'origin': origin}))
    except (ValueError, KeyError) as error:
        sys.exit('ERROR: ' + str(error))

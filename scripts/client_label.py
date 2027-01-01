"""Shared validation for client and movie labels in the Radarr log and dashboard."""
import json
import os
import re
import sys


def client_text(raw):
    """Public client label only. Reject the entire field instead of exposing fragments."""
    if not isinstance(raw, str) or not 1 <= len(raw) <= 80:
        return ''
    name = raw.strip(' ')
    if (re.fullmatch(r'[A-Za-z0-9ÄÖÜäöüßẞ ._+()&#\[\]-]+', name)
            and re.search(r'[A-Za-z0-9ÄÖÜäöüßẞ]', name)
            and not re.search(r'\.\.|\d+\.\d+\.\d+\.\d+|[a-z0-9]\.[a-z]{2,}|[a-z0-9]{24,}|'
                              r'(?:api|access|private)[._ -]*key|passw|token|secret|bearer|auth|'
                              r'session|credential|\b(?:pass|pwd)\b', name, re.I)):
        return name
    return ''


def _movie_text(raw, limit):
    """Keep punctuation and Unicode titles, but never publish a path or a credential."""
    if not isinstance(raw, str) or not 1 <= len(raw) <= limit or not raw.isprintable():
        return ''
    text = raw.strip()
    if (not any(c.isalnum() for c in text)
            or re.search(r'[/\\<>=@]|\b(?:https?|ftp|magnet|mailto|file|data):|\bwww\.|'
                         r'\b[\w.-]+\.(?:invalid|example|internal|local|com|net|org|de|io)(?::\d+)?$|'
                         r'\b(?:user(?:name)?|login):\S|'
                         r'\b\d{1,3}(?:\.\d{1,3}){3}\b|[a-z0-9]{32,}|'
                         r'(?:api|access|private)[._ -]*key|passw(?:ord|ort)|'
                         r'\b(?:token|bearer|auth(?:orization)?|session|credential|pwd|pass)\b[ :_-]+\S|'
                         r'\bsecret\s*:', text, re.I)
            or re.fullmatch(r'(?:\d{4}[-.]\d\d[-.]\d\d|\d\d[-.]\d\d[-.]\d{4})(?:[T ]\d[\d:.+Z-]*)?', text)):
        return ''
    return text


def movie_metadata(title=None, year=None, release=None):
    """Only these optional fields may be used for display, never to drive an upload."""
    result = {}
    title = _movie_text(title, 255)
    if title:
        result['title'] = title
        if type(year) in (str, int) and re.fullmatch(r'(?:18|19|20)[0-9]{2}', str(year)):
            result['year'] = int(year)
    release = _movie_text(release, 200)
    if release and not release.startswith('.'):
        result['release'] = release
    return result


def library_id(raw):
    """Keep local library IDs separate from the external TMDB/TVDB identifiers."""
    if type(raw) in (str, int) and re.fullmatch(r'[1-9][0-9]{0,9}', str(raw)):
        return int(raw)
    return None


def radarr_labels():
    client = client_text(os.getenv('radarr_download_client'))
    if client:
        print('Client-Name:', client)
    data = movie_metadata(os.getenv('radarr_movie_title'), os.getenv('radarr_movie_year'))
    if movie_id := library_id(os.getenv('radarr_movie_id')):
        data['movieId'] = movie_id
        if tmdb := library_id(os.getenv('radarr_movie_tmdbid')):
            data['tmdbId'] = tmdb
    for key in ('radarr_moviefile_scenename', 'radarr_release_title', 'radarr_download_client_release_title'):
        data.update(movie_metadata(release=os.getenv(key)))
        if 'release' in data:
            break
    if data:
        print('Film-Metadaten:', json.dumps(data, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    if sys.argv[1:] == ['--radarr']:
        radarr_labels()
    elif sys.argv[1:] == ['--release']:
        print(movie_metadata(release=os.getenv('ARRPORTER_RELEASE')).get('release', ''))
    else:
        print(client_text(os.environ.get('radarr_download_client', '')))

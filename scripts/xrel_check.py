"""Look up an exact release dirname in xREL's public P2P and Scene APIs."""
import http.client
import json
from pathlib import PurePosixPath
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


LIMIT = 1024 * 1024
API_BASE = 'https://api.xrel.to/v2'
ALTERNATE_API_BASE = 'https://api-alternate.xrel.top/v2'
ENDPOINTS = ('p2p/rls_info.json', 'release/info.json')


class _Forbidden(ValueError):
    """HTTP 403 on a lookup, distinct from a missing release or rate limit."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def valid_name(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _limited_read(response):
    data = response.read(LIMIT + 1)
    if not isinstance(data, bytes) or len(data) > LIMIT:
        raise ValueError('xREL: Antwort überschreitet das Größenlimit oder ist ungültig.')
    return data


def fetch(url):
    """Return bounded bytes; only a timeout permits one retry (15s, then 30s)."""
    request = Request(url, headers={'Accept': 'application/json',
                                   'User-Agent': 'ArrPorter/xREL-name-check'})
    opener = build_opener(NoRedirect())
    for attempt, timeout in enumerate((15, 30)):
        try:
            with opener.open(request, timeout=timeout) as response:
                return _limited_read(response)
        except HTTPError:
            # The caller inspects only an explicit 404 api/id_not_found body.
            raise
        except (OSError, http.client.HTTPException) as error:
            cause = error.reason if isinstance(error, URLError) else error
            if isinstance(cause, TimeoutError) and attempt == 0:
                time.sleep(2)
                continue
            detail = 'Zeitüberschreitung' if isinstance(cause, TimeoutError) else 'Netzwerkfehler'
            raise ValueError(f'xREL: Abruf fehlgeschlagen ({detail}). Keine Übergabe an upPollo.') from None


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Doppeltes JSON-Feld')
        value[key] = item
    return value


def _record(url, read):
    status = 200
    try:
        data = read(url)
    except HTTPError as error:
        try:
            status = error.code
            if status == 403:
                raise _Forbidden('xREL: Abruf fehlgeschlagen (HTTP 403). Keine Übergabe an upPollo.') from None
            if status != 404:
                raise ValueError(f'xREL: Abruf fehlgeschlagen (HTTP {status}). Keine Übergabe an upPollo.') from None
            data = _limited_read(error)
        except (OSError, http.client.HTTPException):
            raise ValueError('xREL: Fehlerantwort nicht lesbar. Keine Übergabe an upPollo.') from None
        finally:
            error.close()
    except (OSError, http.client.HTTPException):
        # Also protect injected transports from exposing URLs or response text.
        raise ValueError('xREL: Netzwerkfehler. Keine Übergabe an upPollo.') from None
    if not isinstance(data, bytes) or len(data) > LIMIT:
        raise ValueError('xREL: Antwort überschreitet das Größenlimit oder ist ungültig.')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('xREL: Ungültige JSON-Antwort. Keine Übergabe an upPollo.') from None
    if not isinstance(value, dict):
        raise ValueError('xREL: Ungültige Antwortstruktur. Keine Übergabe an upPollo.')
    if value.get('error_type') == 'api' and value.get('error') == 'id_not_found' and 'dirname' not in value:
        return None
    if status != 200 or any(key in value for key in ('error_type', 'error', 'error_description')):
        raise ValueError(f'xREL: API-Anfrage fehlgeschlagen (HTTP {status}). Keine Übergabe an upPollo.')
    if not valid_name(value.get('dirname')):
        raise ValueError('xREL: Gültiger Release-Name fehlt in der Antwort. Keine Übergabe an upPollo.')
    return value['dirname']


def lookup(release, read=None, *, log=None):
    """Switch hosts once on HTTP 403. Only api/id_not_found advances P2P to Scene."""
    if not valid_name(release):
        raise ValueError('xREL: Ungültiger Release-Name.')
    read = fetch if read is None else read
    query = urlencode({'dirname': release})
    base = API_BASE
    for endpoint in ENDPOINTS:
        path = f'/{endpoint}?{query}'
        try:
            name = _record(base + path, read)
        except _Forbidden:
            if base == ALTERNATE_API_BASE:
                raise
            # Use only xREL's documented alternate host, never a response-supplied URL.
            base = ALTERNATE_API_BASE
            message = 'xREL: HTTP 403 bei api.xrel.to. Wechsel zu api-alternate.xrel.top.'
            if log is None:
                print(message, file=sys.stderr)
            else:
                log(message)
            name = _record(base + path, read)
        if name is not None:
            return name
    return None


def check(release, names=(), enabled='true', read=None, *, log=None):
    """Plan case-only MKV stem corrections; never write files or infer short names."""
    if not isinstance(enabled, str) or enabled not in {'true', 'false'}:
        raise ValueError('xREL: XREL_CHECK muss true oder false sein.')
    if enabled == 'false':
        return 'xREL: Namensabgleich deaktiviert.', {}
    canonical = lookup(release, read, log=log)
    if canonical is None:
        return f'xREL: Kein Eintrag für {release}. Weiter mit lokalen Prüfungen.', {}
    if canonical.casefold() != release.casefold():
        raise ValueError(f'xREL: Release-Name weicht ab: lokal "{release}", xREL "{canonical}". '
                         'Keine Übergabe an upPollo.')
    if isinstance(names, (str, bytes)):
        raise ValueError('xREL: Ungültige Liste geplanter Dateinamen.')
    corrections, final_names, eligible = {}, set(), 0
    for name in names:
        if not valid_name(name) or '\\' in name:
            raise ValueError('xREL: Ungültiger geplanter Dateipfad.')
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or str(path) != name
                or any(part in {'.', '..'} for part in path.parts)):
            raise ValueError('xREL: Ungültiger geplanter Dateipfad.')
        target = name
        if path.suffix.casefold() == '.mkv' and path.stem.casefold() == canonical.casefold():
            eligible += 1
            target = str(path.with_name(canonical + path.suffix))
            if target != name:
                corrections[name] = target
        if target in final_names:
            raise ValueError(f'xREL: Namenskorrektur erzeugt einen Dateikonflikt: {target}. '
                             'Keine Übergabe an upPollo.')
        final_names.add(target)
    for target in final_names:
        if any(str(parent) in final_names for parent in PurePosixPath(target).parents):
            raise ValueError(f'xREL: Namenskorrektur erzeugt einen Datei-/Ordnerkonflikt: {target}. '
                             'Keine Übergabe an upPollo.')
    if not eligible:
        return (f'xREL: Release-Eintrag "{canonical}" gefunden; für diese MKV-Dateinamen '
                'lässt sich keine Korrektur ableiten.', {})
    report = (f'xREL: Release-Eintrag "{canonical}" gefunden; '
              f'{len(corrections)} MKV-Namenskorrekturen geplant.')
    if corrections:
        report += ' ' + '; '.join(f'"{old}" -> "{new}"' for old, new in corrections.items())
    return report, corrections

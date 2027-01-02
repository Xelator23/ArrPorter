#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""ArrPorter HTTP dashboard for a trusted private network. No login or TLS."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from recovery_mode import config_root
import ui_activity
import ui_logs
import ui_media
import ui_profiles
import ui_services
import ui_settings
import ui_sources
from instance_setup import EXTRA, service_of


VERSION = (ROOT / 'VERSION').read_text(encoding='ascii').strip()
TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.js': 'text/javascript; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png'}
WEB = HERE / 'web'
FILES = {p.name: p for p in WEB.iterdir() if p.suffix in TYPES and p.is_file() and p.resolve() == p}
FILES['icon.png'] = ROOT / 'assets' / 'arrporter-icon.png'
FILES['arrporter-logo.png'] = ROOT / 'assets' / 'arrporter-logo.png'
ACTIONS = {'dry-run', 'apply', 'test-episodes', 'apply-episodes', 'ignore', 'nfos', 'restore'}
NETWORKS = tuple(ipaddress.ip_network(n) for n in ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
MAX_BODY = 128 * 1024
JOB_FIELDS = {'job', 'title', 'release', 'season', 'status', 'message', 'expected', 'scene',
              'videos', 'duplicates', 'extras', 'autoEligible', 'locked', 'updatedAt', 'episodeRecovery'}


def local_ip(value):
    try:
        addr = ipaddress.IPv4Address(value)
        return any(addr in subnet for subnet in NETWORKS)
    except ValueError:
        return False


def runtime_env():
    # Ignore credentials, import events and config overrides inherited from the launcher.
    keys = ('PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'HOME')
    return {k: os.environ[k] for k in keys if k in os.environ} | {'PYTHONDONTWRITEBYTECODE': '1'}


def _read_config(*keys):
    conf = config_root(ROOT) / 'arrporter.conf'
    if not conf.is_file() or conf.resolve() != conf:
        return [''] * len(keys)
    # The caller selects fixed keys. No browser input goes to Bash.
    script = ('set -e; source "$1" >/dev/null; shift; '
              'for key in "$@"; do printf "%s\\0" "${!key-}"; done')
    result = subprocess.run(['bash', '--noprofile', '--norc', '-c', script, 'bash', str(conf), *keys],
                            cwd=ROOT, env=runtime_env(), capture_output=True,
                            stdin=subprocess.DEVNULL, timeout=8, check=False)
    fields = result.stdout.decode().split('\0')
    if result.returncode or len(fields) != len(keys) + 1 or fields[-1]:
        raise RuntimeError('Gemeinsame Konfiguration prüfen.')
    return fields[:-1]


def transit_bases(profiles=None):
    fields = _read_config('RADARR_TRANSIT_BASE', 'SONARR_TRANSIT_BASE')
    bases = {}
    paths = dict(zip(('radarr', 'sonarr'), fields))
    if profiles is not None:
        paths.update(profiles.extra_bases())
    for service, raw in paths.items():
        path = Path(raw)
        if path.is_absolute() and path.parent != path and path.resolve() == path:
            if any(path.is_relative_to(p) or p.is_relative_to(path) for p in bases.values()):
                raise RuntimeError('Getrennte Transitverzeichnisse erforderlich.')
            bases[service] = path
    return bases


def public_message(value, *, ignored=False):
    # CLI validation errors can include local paths or server diagnostics.
    text = ui_activity._text(value)
    if ignored or text.startswith('Ignoriert. NFOs:'):
        if text != 'Manuell ignoriert.' and not ui_logs.IGNORED_NFOS.fullmatch(text):
            return 'Details im lokalen Auftragsprotokoll prüfen.'
    return text or 'Details im lokalen Auftragsprotokoll prüfen.'


class ActivityWatch:
    """Keep only a bounded set of metadata probes, never a shared copy of job data."""
    def __init__(self, paths=()):
        self.stamps = {}
        for path in paths:
            self.watch(path)

    def watch(self, path, meta=None):
        try:
            if meta is None:
                meta = path.lstat()
            stamp = (meta.st_dev, meta.st_ino, meta.st_mtime_ns, meta.st_size)
        except OSError as exc:
            stamp = exc.errno
        self.stamps[path] = stamp

    def revision(self):
        # A process-local change hint, independent of directory iteration order.
        return str(hash(tuple(sorted(self.stamps.items()))))


def overview(watch, media):
    warnings = []
    config = config_root(ROOT)
    watch(config / 'arrporter.conf')
    watch(config / 'sources.json')
    if os.getenv('ARRPORTER_HOOKS_WARNING') == '1':
        warnings.append('Skripte unter config/live konnten nicht aktualisiert werden. '
                        'Bitte das ArrPorter-Containerlog prüfen. Die bisherigen Skriptpfade bleiben nutzbar.')
    result = dict(version=VERSION, mode='off', dryRun=True, extrasOnly=False,
                  canSetMode=False, jobs=[], warnings=warnings)
    profiles = ui_profiles.Profiles(watch)
    result['profiles'] = profiles.public()
    extra = list(profiles.extra_bases())
    for key in profiles.items:
        folder = config / 'instances' if key in extra else config
        watch(folder / key / 'filters.conf')
    try:
        bases = transit_bases(profiles)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        bases = {}
    if not bases:
        warnings.append('Keine Transitpfade gefunden. Prüfe arrporter.conf und die eingebundenen Verzeichnisse.')
    try:
        result['activity'] = ui_activity.snapshot(bases, watch=watch)
    except (ValueError, RuntimeError, OSError):
        result['activity'] = dict(jobs=[], services={}, truncated=False)
        warnings.append('Die letzten Aufträge sind momentan nicht lesbar.')
    connections = profiles.connections()
    media.enrich(result['activity']['jobs'], connections)
    for identifier in bases:
        if service_of(identifier) != 'sonarr' or (identifier in profiles.items and identifier not in connections):
            continue
        try:
            data = invoke('list') if identifier == 'sonarr' else invoke('list', instance=identifier)
            instance = next((p for p in result['profiles']['items'] if p['id'] == identifier), {})
            for key in ('mode', 'canSetMode', 'dryRun', 'extrasOnly'):
                if key in data:
                    instance[key] = data[key]
                    if identifier == 'sonarr':
                        result[key] = data[key]
            for row in data['jobs']:
                if isinstance(row, dict) and re.fullmatch('[a-f0-9]{64}', str(row.get('job', ''))):
                    job = {'instance': identifier}
                    for key, value in row.items():
                        if key not in JOB_FIELDS or (key == 'episodeRecovery' and not isinstance(value, bool)):
                            continue
                        # A missing pack name must not fall back to the last episode's release.
                        if isinstance(value, str) and not (key == 'release' and value == ''):
                            value = public_message(value, ignored=key == 'message' and row.get('status') == 'ignored')
                        if isinstance(value, (str, bool, int, type(None))):
                            job[key] = value
                    result['jobs'].append(job)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            warnings.append(f'Wiederherstellung für {identifier} nicht verfügbar. Filter, Rechte und jq prüfen.')
    result['sources'] = ui_sources.read_sources(ROOT)
    ui_sources.assign(result['activity']['jobs'], result['sources']['items'])
    result['settings'] = ui_settings.read_settings(extra)
    return result


def invoke(action, target=None, *, instance='sonarr'):
    cmd = ['bash', str(HERE / 'sonarr-uppollo.sh'), '--recovery', action, '--json']
    if target:
        cmd.append(target)
    if service_of(instance) != 'sonarr':
        raise ValueError('Wiederherstellung erfordert eine Sonarr-Instanz.')
    result = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, check=False,
                            env={**runtime_env(), 'ARRPORTER_INSTANCE': instance}, cwd=ROOT,
                            timeout=30 if action == 'list' else None)
    try:
        data = json.loads(result.stdout)
    except (UnicodeError, ValueError):
        raise RuntimeError('ArrPorter-Konfiguration und CLI prüfen.') from None
    if not isinstance(data, dict):
        raise RuntimeError('Ungültige CLI-Antwort.')
    if result.returncode or 'error' in data:
        raise ValueError(data.get('error', 'Auftrag abgebrochen.'))
    if ((action == 'list' and not isinstance(data.get('jobs'), list)) or
            (action != 'list' and not isinstance(data.get('message'), str))):
        raise RuntimeError('Unvollständige CLI-Antwort.')
    return data


def action_request(fields):
    if not isinstance(fields, dict) or not isinstance(fields.get('action'), str):
        raise ValueError('Aktion fehlt.')
    action = fields['action']
    if action == 'profile':
        return action, fields
    if 'instance' in fields and action in ACTIONS | {'mode', 'refresh'}:
        instance = fields.pop('instance')
        if service_of(instance) != 'sonarr':
            raise ValueError('Sonarr-Instanz erforderlich.')
        return 'instance-action', (instance, *action_request(fields))
    if action in ACTIONS and set(fields) == {'action', 'job'}:
        job = fields['job']
        if isinstance(job, str) and re.fullmatch('[a-f0-9]{64}', job):
            return action, job
    if action == 'refresh' and set(fields) == {'action'}:
        return action, None
    if (action == 'sources' and set(fields) == {'action', 'version', 'items'}
            and isinstance(fields['version'], str) and isinstance(fields['items'], list)):
        return action, (fields['version'], fields['items'])
    if action == 'mode' and set(fields) == {'action', 'mode'} and fields['mode'] in ('off', 'manual', 'auto'):
        return action, fields['mode']
    if (action == 'settings' and set(fields) == {'action', 'section', 'version', 'values'}
            and isinstance(fields['section'], str) and (fields['section'] in ('general', 'radarr', 'sonarr')
            or EXTRA.fullmatch(fields['section'])) and isinstance(fields['version'], str)
            and isinstance(fields['values'], dict) and fields['values']):
        return action, (fields['section'], fields['version'], fields['values'])
    raise ValueError('Ungültige Aktion oder Auftrags-ID.')


class Server(ThreadingHTTPServer):
    request_queue_size = 24

    def __init__(self, address, public_host=None):
        host = public_host or address[0]
        if not local_ip(host) or address[0] not in (host, '0.0.0.0'):
            raise ValueError('Eine lokale IPv4-Adresse für den Aufruf angeben.')
        self.hosts = {host}
        if ipaddress.IPv4Address(host).is_loopback:
            self.hosts.add('localhost')
        self.csrf = secrets.token_urlsafe(32)
        self.writer = threading.Lock()
        self.watched = ()
        self.media = ui_media.Media()
        self.services = ui_services.Monitor()
        self.readers = threading.BoundedSemaphore(4)
        self.clients = threading.BoundedSemaphore(32)
        super().__init__(address, Handler)

    def verify_request(self, request, client_address):
        return local_ip(client_address[0])

    def server_close(self):
        self.services.close()
        super().server_close()

    def process_request(self, request, client_address):
        if not self.clients.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            self.clients.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.clients.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def log_message(self, fmt, *args):
        pass  # No requests, credentials or job details in server logs.

    def reply(self, status, data, mime='application/json; charset=utf-8'):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def request_api(self, post):
        # Refuse unrelated hosts even if their DNS points at this private address.
        host = self.headers.get('Host', '')
        if (len(self.headers.get_all('Host', [])) != 1
                or not re.fullmatch(r'[a-z0-9.]+(?::[0-9]{1,5})?', host)
                or host.partition(':')[0] not in self.server.hosts
                or self.headers.get('Sec-Fetch-Site', '') == 'cross-site'):
            return self.reply(403, {'error': 'Bitte die eingerichtete lokale Adresse öffnen.'})
        if not post:
            if self.path == '/api/services':
                return self.reply(200, self.server.services.snapshot())
            name = self.path[1:] or 'index.html'
            if name in FILES:
                file = FILES[name]
                return self.reply(200, file.read_bytes(), TYPES[file.suffix])
            route = re.fullmatch(r'/api/(log|cover)/((?:radarr|sonarr)(?:-[a-z0-9][a-z0-9-]{0,39})?)/([0-9a-f]{64})', self.path)
            if route and route[1] == 'cover':
                image = self.server.media.cover(route[2], route[3], ui_profiles.Profiles().connections())
                return self.reply(200, *image) if image else self.reply(404, {})
            log_request = route
            if self.path in ('/api/jobs', '/api/changes') or log_request:
                if not self.server.readers.acquire(blocking=False):
                    return self.reply(503, {'error': 'Bitte in Kürze erneut laden.'})
                try:
                    media_revision = self.server.media.revision
                    if self.path == '/api/changes':
                        return self.reply(200, {'revision': ActivityWatch(self.server.watched).revision()
                                                + ':' + str(media_revision)})
                    if log_request:
                        bases = transit_bases(ui_profiles.Profiles())
                        try:
                            service = service_of(route[2])
                            log = ui_logs.read_log({service: bases[route[2]]}, service, route[3])
                        except (FileNotFoundError, KeyError):
                            return self.reply(404, {'error': 'Kein lesbares Protokoll für diesen Auftrag gefunden.'})
                        return self.reply(200, log)
                    changes = ActivityWatch()
                    result = overview(changes.watch, self.server.media)
                    self.server.services.config_changed(result['profiles']['version'])
                    self.server.watched = tuple(changes.stamps)
                    return self.reply(200, dict(result, revision=changes.revision() + ':' + str(media_revision),
                                                csrf=self.server.csrf))
                finally:
                    self.server.readers.release()
            if self.path == '/healthz':
                return self.reply(200, {'version': VERSION})
            return self.reply(404, {})
        if (self.path != '/api/action' or self.headers.get_all('Origin') != ['http://' + host]
                or not secrets.compare_digest(self.headers.get('X-CSRF-Token', '').encode(), self.server.csrf.encode())
                or self.headers.get_content_type() != 'application/json' or 'Transfer-Encoding' in self.headers):
            return self.reply(403, {'error': 'Anfrage abgelehnt. Ansicht neu laden.'})
        size = self.headers.get('Content-Length', '')
        if (len(self.headers.get_all('Content-Length', [])) != 1 or not re.fullmatch('[0-9]{1,6}', size)
                or not 1 <= int(size) <= MAX_BODY):
            return self.reply(400, {'error': 'Ungültige Nachricht.'})
        action, target = action_request(json.loads(self.rfile.read(int(size))))
        if not self.server.writer.acquire(blocking=False):
            return self.reply(409, {'error': 'Eine Aktion läuft bereits.'})
        try:
            if action == 'profile':
                message = ui_profiles.action(target, observe=self.server.services.manual_result)
                if target['op'] != 'test':
                    self.server.services.config_changed()
                return self.reply(200, {'message': message})
            if action == 'instance-action':
                instance, action, target = target
                if instance not in ui_profiles.Profiles().connections():
                    raise ValueError('Sonarr-Instanz fehlt oder ist deaktiviert.')
                result = invoke(action, target, instance=instance)
            elif action == 'sources':
                result = ui_sources.save_sources(ROOT, *target)
            elif action == 'settings':
                result = ui_settings.save_settings(*target)
            else:
                result = invoke(action, target)
            ignored = action in ('ignore', 'nfos')
            return self.reply(200, {'message': public_message(result['message'], ignored=ignored)})
        finally:
            self.server.writer.release()

    def do_GET(self):
        try:
            self.request_api(self.command == 'POST')
        except (BrokenPipeError, ConnectionResetError):
            return  # The browser can cancel an in-flight read when leaving the dashboard.
        except (json.JSONDecodeError, UnicodeError, RecursionError):
            self.reply(400, {'error': 'Ungültiges JSON.'})
        except ValueError as exc:
            self.reply(409, {'error': public_message(str(exc))})
        except (RuntimeError, OSError, subprocess.SubprocessError):
            self.reply(503, {'error': 'ArrPorter nicht erreichbar. Konfiguration und CLI prüfen.'})

    do_POST = do_GET


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version='ArrPorter v' + VERSION)
    parser.add_argument('--bind', default=os.getenv('ARRPORTER_BIND', '127.0.0.1'))
    parser.add_argument('--public-host', default=os.getenv('ARRPORTER_HOST'),
                        help='Aufruf-IP bei Container-Portweiterleitung')
    parser.add_argument('--port', default=8781, type=int)
    args = parser.parse_args()
    if args.bind == '0.0.0.0' and not args.public_host:
        parser.error('Bei Portweiterleitung die Heimnetz-IP mit --public-host angeben.')
    if not 1 <= args.port <= 65535:
        parser.error('Ungültiger Port.')
    os.umask(0o077)
    ui_settings.ROOT = config_root(ROOT)
    with Server((args.bind, args.port), args.public_host) as server:
        server.services.start()
        print(f'ArrPorter v{VERSION} · http://{args.public_host or args.bind}:{args.port} · '
              'ohne Anmeldung, nur im vertrauenswürdigen Netz betreiben.', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f'Fehler: {exc}')

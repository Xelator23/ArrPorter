#!/usr/bin/env python3
"""Optional, authenticated Sonarr jobs UI. All job operations use the existing CLI."""
import argparse
import base64
import binascii
import getpass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit


HERE = Path(__file__).resolve().parent
FILES = {'index.html': 'text/html; charset=utf-8', 'style.css': 'text/css; charset=utf-8',
         'app.js': 'text/javascript; charset=utf-8', 'portal.svg': 'image/svg+xml'}
ACTIONS = {'dry-run', 'apply', 'ignore', 'restore'}


def invoke(action, target=None):
    cmd = ['bash', str(HERE / 'sonarr-uppollo.sh'), '--recovery', action, '--json']
    if target:
        cmd.append(target)
    result = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, check=False)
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
    if action in ACTIONS and set(fields) == {'action', 'job'}:
        job = fields['job']
        if isinstance(job, str) and re.fullmatch('[a-f0-9]{64}', job):
            return action, job
    if action == 'refresh' and set(fields) == {'action'}:
        return action, None
    if action == 'mode' and set(fields) == {'action', 'mode'} and fields['mode'] in ('off', 'manual', 'auto'):
        return action, fields['mode']
    raise ValueError('Ungültige Aktion oder Auftrags-ID.')


def auth_path():
    script = 'source "$1/../scripts/load-config.sh" "$1" && printf %s "$TRANSIT_BASE"'
    result = subprocess.run(['bash', '-ec', script, 'bash', str(HERE)], capture_output=True)
    base = Path(result.stdout.decode())
    state = base / '_state'
    if result.returncode or not base.is_absolute() or base == base.parent or state.resolve() != state:
        raise ValueError('Sonarr-Transitpfad prüfen.')
    return state / '.recovery-ui.auth'


def derive(password, salt):
    return hashlib.scrypt(password, salt=salt, n=2**15, r=8, p=3, maxmem=64*1024**2)


def setup(path):
    if not sys.stdin.isatty():
        raise ValueError('Passwort über ein interaktives Terminal setzen (docker exec -it).')
    password = getpass.getpass('Passwort für arrporter (mindestens 12 Zeichen): ')
    if len(password) < 12 or password != getpass.getpass('Passwort wiederholen: '):
        raise ValueError('Passwort zu kurz oder Eingaben verschieden.')
    salt = secrets.token_bytes(16)
    record = salt + derive(password.encode(), salt)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(record)
    print('Anmeldung als arrporter eingerichtet.')


class Server(ThreadingHTTPServer):
    def __init__(self, address, record):
        if len(record) != 80:
            raise ValueError('Ungültige Anmeldedatei.')
        self.record = record
        self.csrf = secrets.token_urlsafe(32)
        self.login_key = secrets.token_bytes(32)
        self.guard = threading.Lock()
        self.writer = threading.Lock()
        self.failures = []
        self.proof = None
        super().__init__(address, Handler)

    def verify(self, header):
        if not header.startswith('Basic ') or len(header) > 4096:
            return False
        try:
            user, password = base64.b64decode(header[6:], validate=True).split(b':', 1)
        except (ValueError, binascii.Error):
            return False
        # Cache only a process-local comparison token after a successful login.
        with self.guard:
            token = hashlib.blake2b(password, key=self.login_key, digest_size=32).digest()
            if user == b'arrporter' and self.proof and secrets.compare_digest(token, self.proof):
                return True
            now = time.monotonic()
            self.failures = [t for t in self.failures if now-t < 60]
            if len(self.failures) >= 10:
                return False
            if (user == b'arrporter'
                    and secrets.compare_digest(derive(password, self.record[:16]), self.record[16:])):
                self.proof = token
                return True
            self.failures.append(now)
            return False


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def log_message(self, fmt, *args):
        pass  # No requests, credentials or job details in server logs.

    def reply(self, status, data, mime='application/json; charset=utf-8'):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        if status == 401:
            self.send_header('WWW-Authenticate', 'Basic realm="ArrPorter", charset="UTF-8"')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def request_api(self, post):
        if not self.server.verify(self.headers.get('Authorization', '')):
            return self.reply(401, {'error': 'Anmeldung erforderlich.'})
        if not post:
            name = self.path[1:] or 'index.html'
            if name in FILES:
                return self.reply(200, (HERE / 'web' / name).read_bytes(), FILES[name])
            if self.path == '/api/jobs':
                return self.reply(200, dict(invoke('list'), csrf=self.server.csrf))
            return self.reply(404, {})
        origin = urlsplit(self.headers.get('Origin', ''))
        if (self.path != '/api/action' or origin.scheme not in ('http', 'https')
                or origin.netloc != self.headers.get('Host')
                or not secrets.compare_digest(self.headers.get('X-CSRF-Token', '').encode(), self.server.csrf.encode())
                or self.headers.get_content_type() != 'application/json' or 'Transfer-Encoding' in self.headers):
            return self.reply(403, {'error': 'Anfrage abgelehnt. Ansicht neu laden.'})
        size = self.headers.get('Content-Length', '')
        if not re.fullmatch('[0-9]{1,4}', size) or not 1 <= int(size) <= 1024:
            return self.reply(400, {'error': 'Ungültige Nachricht.'})
        action, target = action_request(json.loads(self.rfile.read(int(size))))
        if not self.server.writer.acquire(blocking=False):
            return self.reply(409, {'error': 'Eine Aktion läuft bereits.'})
        try:
            result = invoke(action, target)
            return self.reply(200, {'message': result['message']})
        finally:
            self.server.writer.release()

    def do_GET(self):
        try:
            self.request_api(self.command == 'POST')
        except (json.JSONDecodeError, UnicodeError):
            self.reply(400, {'error': 'Ungültiges JSON.'})
        except ValueError as exc:
            self.reply(409, {'error': str(exc)})
        except (RuntimeError, OSError):
            self.reply(503, {'error': 'ArrPorter nicht erreichbar. Konfiguration und CLI prüfen.'})

    do_POST = do_GET


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--init', action='store_true', help='Passwort einmalig interaktiv anlegen')
    parser.add_argument('--bind', default='127.0.0.1', help='IPv4-Adresse, im LAN nur mit TLS')
    parser.add_argument('--port', default=8780, type=int)
    parser.add_argument('--cert')
    parser.add_argument('--key')
    args = parser.parse_args()
    os.umask(0o077)
    path = auth_path()
    if args.init:
        return setup(path)
    address = ipaddress.IPv4Address(args.bind)
    if bool(args.cert) != bool(args.key) or (not address.is_loopback and not args.cert):
        parser.error('Für das Heimnetz --cert und --key angeben oder einen lokalen HTTPS-Proxy verwenden.')
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError('Anmeldedatei fehlt oder unsichere Rechte. Erst --init ausführen (Modus 600).')
    with Server((str(address), args.port), path.read_bytes()) as server:
        if args.cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(args.cert, args.key)
            server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        print(f"ArrPorter auf {'https' if args.cert else 'http'}://{address}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f'Fehler: {exc}')

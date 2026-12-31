"""Loopback-only UI tests. No production config, API or upload is used."""
import base64
import contextlib
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import recovery_ui as ui


JOB = 'a' * 64


class RecoveryHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        salt = b'0' * 16
        password = b'local test only'
        cls.auth = 'Basic ' + base64.b64encode(b'arrporter:' + password).decode()
        cls.server = ui.Server(('127.0.0.1', 0), salt + ui.derive(password, salt))
        cls.addClassCleanup(cls.server.server_close)
        cls.origin = 'http://%s:%d' % cls.server.server_address
        thread = threading.Thread(target=cls.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 5)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        mock = patch.object(ui, 'invoke')
        self.invoke = mock.start()
        self.addCleanup(mock.stop)

    def request(self, path, body=None, **headers):
        defaults = {'Authorization': self.auth}
        if body is not None:
            defaults.update({'Origin': self.origin, 'Content-Type': 'application/json',
                             'X-CSRF-Token': self.server.csrf})
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        defaults.update(headers)
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            connection.request('GET' if body is None else 'POST', path, body=body,
                               headers={k: v for k, v in defaults.items() if v is not None})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_authentication_required_for_ui_jobs_and_writes(self):
        wrong = 'Basic ' + base64.b64encode(b'arrporter:wrong').decode()
        for path, body, auth in (('/', None, None), ('/api/jobs', None, wrong),
                                 ('/api/action', {'action': 'refresh'}, None)):
            with self.subTest(path=path):
                status, headers, reply = self.request(path, body, Authorization=auth)
                self.assertEqual(status, 401)
                self.assertIn('Basic', headers['WWW-Authenticate'])
                self.assertNotIn(self.server.csrf.encode(), reply)
        self.invoke.assert_not_called()

    def test_assets_and_jobs(self):
        for name, mime in ui.FILES.items():
            path = '/' if name == 'index.html' else '/' + name
            with self.subTest(path=path):
                code, headers, body = self.request(path)
                self.assertEqual(code, 200)
                self.assertEqual(headers['Content-Type'], mime)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
                self.assertEqual(body, (ui.HERE / 'web' / name).read_bytes())
        self.assertEqual(self.request('/unknown')[0], 404)
        self.assertEqual(self.request('/api/action')[0], 404)
        self.invoke.return_value = {'mode': 'manual', 'jobs': [{'job': JOB}]}
        code, _, body = self.request('/api/jobs')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), dict(self.invoke.return_value, csrf=self.server.csrf))
        self.invoke.assert_called_once_with('list')

    def test_csrf_origin_and_content_type_required(self):
        for headers in ({'Origin': None}, {'Origin': 'https://other.invalid'},
                        {'X-CSRF-Token': None}, {'X-CSRF-Token': 'incorrect'},
                        {'Content-Type': 'text/plain'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request('/api/action', {'action': 'refresh'}, **headers)[0], 403)
        self.assertEqual(self.request('/api/action', b'{')[0], 400)
        self.assertEqual(self.request('/api/action', b' ' * 1025)[0], 400)
        self.invoke.assert_not_called()

    def test_actions_and_modes_use_cli(self):
        self.invoke.return_value = {'message': 'OK', 'private': 'server-only'}
        cases = [({'action': 'refresh'}, None)]
        cases.extend(({'action': action, 'job': JOB}, JOB)
                     for action in ('dry-run', 'apply', 'ignore', 'restore'))
        cases.extend(({'action': 'mode', 'mode': mode}, mode) for mode in ('manual', 'auto', 'off'))
        for fields, target in cases:
            with self.subTest(fields=fields):
                code, _, body = self.request('/api/action', fields)
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body), {'message': 'OK'})
                self.invoke.assert_called_once_with(fields['action'], target)
                self.invoke.reset_mock()

    def test_invalid_targets_and_busy_writer_never_run_a_command(self):
        for fields in ({'action': 'apply'}, {'action': 'ignore', 'job': 'short'},
                       {'action': 'restore', 'job': 'z' * 64}, {'action': 'apply', 'job': 5},
                       {'action': 'mode', 'mode': 'invalid'}, {'action': 'mode', 'job': JOB},
                       {'action': 'refresh', 'job': JOB}, {'action': 'scan'}, []):
            with self.subTest(fields=fields):
                self.assertEqual(self.request('/api/action', fields)[0], 409)
        with self.server.writer:
            self.assertEqual(self.request('/api/action', {'action': 'refresh'})[0], 409)
        self.invoke.assert_not_called()

    def test_failure_does_not_leave_write_lock_or_serve_debug_output(self):
        self.invoke.side_effect = [ValueError('Keine Freigabe.'), RuntimeError('private detail'),
                                   {'message': 'OK'}]
        for status in (409, 503, 200):
            code, _, body = self.request('/api/action', {'action': 'dry-run', 'job': JOB})
            self.assertEqual(code, status)
            self.assertNotIn(b'private detail', body)


class RecoveryCLITests(unittest.TestCase):
    def test_setup_requires_interactive_confirmation_and_preserves_existing_login(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(sys, 'stdin') as terminal, \
                patch.object(ui.getpass, 'getpass') as prompt, contextlib.redirect_stdout(io.StringIO()):
            target = Path(temp) / '_state' / '.recovery-ui.auth'
            terminal.isatty.return_value = False
            with self.assertRaises(ValueError):
                ui.setup(target)
            prompt.assert_not_called()
            terminal.isatty.return_value = True
            prompt.side_effect = ['first local password', 'second local password']
            with self.assertRaises(ValueError):
                ui.setup(target)
            self.assertFalse(target.exists())
            prompt.side_effect = None
            prompt.return_value = 'local test password'
            ui.setup(target)
            record = target.read_bytes()
            self.assertEqual(len(record), 80)
            self.assertNotIn(prompt.return_value.encode(), record)
            with self.assertRaises(FileExistsError):
                ui.setup(target)
            self.assertEqual(target.read_bytes(), record)

    def test_json_command_and_no_output_leaks_on_invalid_cli_response(self):
        with patch.object(ui.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, b'{"message":"OK"}')
            self.assertEqual(ui.invoke('dry-run', JOB), {'message': 'OK'})
            args = run.call_args.args[0]
            self.assertEqual(args[:2], ['bash', str(ui.HERE / 'sonarr-uppollo.sh')])
            self.assertEqual(args[2:4], ['--recovery', 'dry-run'])
            self.assertCountEqual(args[4:], ['--json', JOB])
            self.assertTrue(run.call_args.kwargs['capture_output'])
            self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)
            run.return_value = subprocess.CompletedProcess([], 1, b'{"error":"Kein Auftrag"}')
            with self.assertRaisesRegex(ValueError, 'Kein Auftrag'):
                ui.invoke('list')
            for output in (b'', b'private log\n{"jobs":[]}', b'\xff'):
                run.return_value = subprocess.CompletedProcess([], 1, output, b'private detail')
                with self.assertRaises(RuntimeError) as error:
                    ui.invoke('list')
                self.assertNotIn('private', str(error.exception))
            for action, output in (('list', b'null'), ('list', b'{"jobs":{}}'), ('refresh', b'{}')):
                run.return_value = subprocess.CompletedProcess([], 0, output)
                with self.assertRaises(RuntimeError):
                    ui.invoke(action)

    def test_bind_defaults_to_loopback_and_lan_requires_both_tls_files(self):
        path = MagicMock()
        path.is_file.return_value = True
        path.is_symlink.return_value = False
        path.stat.return_value.st_mode = 0o600
        path.read_bytes.return_value = b'x' * 80
        with patch.object(ui, 'auth_path', return_value=path), patch.object(ui.os, 'umask'), \
                patch.object(ui, 'Server') as server, patch.object(ui.ssl, 'SSLContext') as tls, \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            for args in (['--bind', '0.0.0.0'], ['--bind', '192.168.1.3', '--key', 'key.pem'],
                         ['--cert', 'cert.pem']):
                with self.subTest(args=args), patch.object(sys, 'argv', ['ui', *args]), self.assertRaises(SystemExit):
                    ui.main()
            server.assert_not_called()
            with patch.object(sys, 'argv', ['ui']):
                ui.main()
            self.assertEqual(server.call_args.args[0][0], '127.0.0.1')
            tls.assert_not_called()
            with patch.object(sys, 'argv', ['ui', '--bind', '0.0.0.0', '--cert', 'cert.pem', '--key', 'key.pem']):
                ui.main()
            tls.assert_called_once_with(ui.ssl.PROTOCOL_TLS_SERVER)
            tls.return_value.load_cert_chain.assert_called_once_with('cert.pem', 'key.pem')
            self.assertTrue(tls.return_value.wrap_socket.call_args.kwargs['server_side'])


if __name__ == '__main__':
    unittest.main()

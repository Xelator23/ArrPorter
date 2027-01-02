"""Loopback-only UI tests. No production config, API or upload is used."""
import os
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
from unittest.mock import patch

import recovery_ui as ui


JOB = 'a' * 64


class RecoveryHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ui.Server(('127.0.0.1', 0))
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
        defaults = {}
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

    def test_no_login_and_reject_untrusted_hosts(self):
        for bad in ['evil.invalid', '127.0.0.1.invalid:8781', 'user@127.0.0.1', '127.0.0.1/path']:
            self.assertEqual(self.request('/api/jobs', Host=bad)[0], 403)
            self.assertEqual(self.request('/api/changes', Host=bad)[0], 403)
        self.assertEqual(self.request('/api/changes', **{'Sec-Fetch-Site': 'cross-site'})[0], 403)
        self.assertEqual(self.request('/api/changes?path=/tmp')[0], 404)
        self.assertEqual(self.request('/', **{'Sec-Fetch-Site': 'cross-site'})[0], 403)
        code, headers, body = self.request('/healthz')
        self.assertEqual(code, 200)
        self.assertNotIn('WWW-Authenticate', headers)
        self.assertEqual(json.loads(body), {'version': ui.VERSION})
        self.assertFalse(self.server.verify_request(None, ('198.51.100.1', 80)))
        self.assertTrue(self.server.verify_request(None, ('192.168.3.2', 80)))
        self.invoke.assert_not_called()

    def test_services_only_serves_cached_results(self):
        self.assertEqual(self.request('/api/services', Host='another.invalid')[0], 403)
        self.assertEqual(self.request('/api/services', **{'Sec-Fetch-Site': 'cross-site'})[0], 403)
        self.assertEqual(self.request('/api/services?url=other')[0], 404)
        with patch.object(ui.ui_media, 'probe_connection') as probe, patch.object(ui, 'overview') as overview:
            for _ in range(2):
                code, headers, body = self.request('/api/services')
                self.assertEqual(code, 200)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(json.loads(body), {'version': None, 'services': {}})
            probe.assert_not_called()
            overview.assert_not_called()
        self.invoke.assert_not_called()

    def changes(self):
        code, headers, body = self.request('/api/changes')
        self.assertEqual(code, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        result = json.loads(body)
        self.assertEqual(set(result), {'revision'})
        self.assertIsInstance(result['revision'], str)
        self.assertNotIn(JOB.encode(), body)
        return result['revision']

    def test_changes_track_both_services_without_rerunning_overview(self):
        self.invoke.return_value = {'jobs': []}
        with tempfile.TemporaryDirectory() as root, \
                patch.object(ui.ui_settings, 'read_settings', return_value={}), \
                patch.object(ui.ui_sources, 'read_sources', return_value={'items': []}), \
                patch.object(ui, 'transit_bases') as load:
            bases = load.return_value = {s: Path(root).resolve() / s for s in ('radarr', 'sonarr')}
            for base in bases.values():
                for folder in ('_state', '_events', '_logs'):
                    (base / folder).mkdir(parents=True)
            movie = bases['radarr'] / '_state' / (JOB + '.json')
            log = bases['sonarr'] / '_logs' / (JOB + '.log')
            cleanup = bases['radarr'] / '_logs' / 'cleanup.log'
            new_log = bases['radarr'] / '_logs' / ('b' * 64 + '.log')
            event = bases['sonarr'] / '_events' / JOB
            event.mkdir()
            log.write_text('Import\n')
            cleanup.write_text('Start\n')
            movie.write_text('{"status":"preparing"}')
            first = json.loads(self.request('/api/jobs')[2])['revision']
            self.assertEqual(self.changes(), first)
            # A second tab with the same data must not trigger an endless refresh loop.
            self.assertEqual(json.loads(self.request('/api/jobs')[2])['revision'], first)
            with patch.object(ui.ui_activity, 'snapshot', side_effect=AssertionError('unexpected scan')):
                for path, content in ((log, 'Import\nERROR\n'), (movie, '{"status":"cleaned"}'),
                                      (cleanup, 'Start\nEnd\n'), (event / 'plan.json', '{}'),
                                      (new_log, 'New\n')):
                    before = self.changes()
                    path.write_text(content)
                    if path.parent == event or path == new_log:
                        os.utime(path.parent, (1600000000, 1600000000))
                    self.assertNotEqual(self.changes(), before, path)
            self.assertEqual(load.call_count, 2)
            self.assertEqual(self.invoke.call_count, 2)
            self.assertEqual(json.loads(self.request('/api/jobs')[2])['revision'], self.changes())

    def test_change_during_slow_list_is_not_lost(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(ui.ui_settings, 'read_settings', return_value={}), \
                patch.object(ui.ui_sources, 'read_sources', return_value={'items': []}), \
                patch.object(ui, 'transit_bases', return_value={'sonarr': Path(root).resolve()}):
            folder = Path(root) / '_logs'
            folder.mkdir()
            log = folder / (JOB + '.log')
            log.write_text('Start\n')

            def slow_list(action):
                log.write_text('Start\nDone\n')
                return {'jobs': []}

            self.invoke.side_effect = slow_list
            first = json.loads(self.request('/api/jobs')[2])['revision']
            self.assertNotEqual(self.changes(), first)

    def test_log_route_allows_only_a_service_and_a_job(self):
        url = '/api/log/radarr/' + JOB
        with patch.object(ui, 'transit_bases', return_value={}) as bases:
            for bad in [url + '.log', url + '?raw=1', url[:-1], url.upper(), url + '/../config',
                        '/api/log/other/' + JOB, url + '%2f', '/api/log/sonarr/cleanup']:
                self.assertEqual(self.request(bad)[0], 404, bad)
            self.assertEqual(self.request(url, **{'Sec-Fetch-Site':'cross-site'})[0], 403)
            self.assertEqual(self.request(url, Host='evil.invalid')[0], 403)
            self.assertEqual(self.request(url, {})[0], 403)
            bases.assert_not_called()
            status, _, body = self.request(url)
            self.assertEqual(status, 404)
            self.assertNotIn(JOB.encode(), body)
        self.invoke.assert_not_called()

    @unittest.skipUnless(hasattr(os, 'O_PATH'), 'Log reader requires Linux')
    def test_log_route_isolated_no_store_and_sanitized(self):
        with tempfile.TemporaryDirectory() as root:
            bases = {service: Path(root) / service for service in ('radarr', 'sonarr')}
            with patch.object(ui, 'transit_bases', return_value=bases):
                for count, (service, base) in enumerate(bases.items(), 1):
                    folder = base / '_logs'
                    folder.mkdir(parents=True)
                    msg = f'Extras: {count} aktuelle Dateien übernommen.'
                    (folder / (JOB + '.log')).write_text(msg + '\nAPI_KEY=private\n/data/private\n', encoding='utf-8')
                    url = f'/api/log/{service}/{JOB}'
                    status, headers, body = self.request(url)
                    self.assertEqual(status, 200)
                    self.assertEqual(headers['Cache-Control'], 'no-store')
                    self.assertNotIn(b'private', body)
                    data = json.loads(body)
                    self.assertEqual(data['lines'][0], msg)
                    self.assertTrue(data['redacted'])
                    self.assertFalse(data['truncated'])
                    self.assertEqual(self.request(url.replace(JOB, 'b' * 64))[0], 404)
        self.invoke.assert_not_called()

    def test_setting_actions_and_no_custom_paths(self):
        payload = dict(action='settings', section='sonarr', version='hash', values={'EXCLUDED_GROUPS':['G']})
        with patch.object(ui.ui_settings, 'save_settings', return_value={'message':'OK'}) as save:
            self.assertEqual(self.request('/api/action', payload)[0], 200)
            save.assert_called_once_with('sonarr', 'hash', payload['values'])
            for bad in [dict(payload, section='../'), dict(payload, values=[]), dict(payload, path='override')]:
                self.assertEqual(self.request('/api/action', bad)[0], 409)
            self.assertEqual(save.call_count, 1)
        self.invoke.assert_not_called()

    def test_source_actions_never_invoke_import_or_accept_custom_paths(self):
        payload = dict(action='sources', version='new', items=[])
        with patch.object(ui.ui_sources, 'save_sources', return_value={'message': 'OK'}) as save:
            self.assertEqual(self.request('/api/action', payload)[0], 200)
            save.assert_called_once_with(ui.ROOT, 'new', [])
            for bad in [dict(payload, path='/custom'), dict(payload, version=None), dict(payload, items={})]:
                self.assertEqual(self.request('/api/action', bad)[0], 409)
            self.assertEqual(self.request('/api/action', payload, **{'X-CSRF-Token': None})[0], 403)
            self.assertEqual(save.call_count, 1)
        self.invoke.assert_not_called()

    def test_assets_and_jobs(self):
        for name, asset in ui.FILES.items():
            mime = ui.TYPES[asset.suffix]
            path = '/' if name == 'index.html' else '/' + name
            with self.subTest(path=path):
                code, headers, body = self.request(path)
                self.assertEqual(code, 200)
                self.assertEqual(headers['Content-Type'], mime)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
                self.assertEqual(body, asset.read_bytes())
        self.assertEqual(self.request('/unknown')[0], 404)
        self.assertEqual(self.request('/api/action')[0], 404)
        self.invoke.return_value = {'mode': 'manual', 'jobs': [{'job': JOB, 'key':'no-leak'}]}
        with patch.object(ui,'transit_bases',return_value={'sonarr':Path('/example')}), \
                patch.object(ui.ui_activity, 'snapshot', return_value={'jobs': []}), \
                patch.object(ui.ui_settings, 'read_settings', return_value={}):
            code, _, body = self.request('/api/jobs')
        self.assertEqual(code, 200)
        self.assertNotIn(b'no-leak', body)
        self.assertEqual(json.loads(body)['jobs'], [{'job': JOB, 'instance': 'sonarr'}])
        self.assertEqual(json.loads(body)['csrf'], self.server.csrf)
        self.invoke.assert_called_once_with('list')

    def test_hook_update_failure_is_visible_on_dashboard(self):
        self.invoke.return_value = {'jobs': []}
        with patch.dict(os.environ, ARRPORTER_HOOKS_WARNING='1'), \
                patch.object(ui, 'transit_bases', return_value={}), \
                patch.object(ui.ui_activity, 'snapshot', return_value={'jobs': []}), \
                patch.object(ui.ui_settings, 'read_settings', return_value={}):
            code, _, body = self.request('/api/jobs')
        self.assertEqual(code, 200)
        self.assertIn('config/live', json.loads(body)['warnings'][0])

    def test_cli_details_are_filtered_from_public_responses(self):
        private = '/data/private/secret.mkv'
        self.invoke.return_value = {'jobs': [{'job': JOB, 'message': private, 'title': 'Serie'}]}
        with patch.object(ui, 'transit_bases', return_value={'sonarr': Path('/example')}), \
                patch.object(ui.ui_activity, 'snapshot', return_value={'jobs': []}), \
                patch.object(ui.ui_settings, 'read_settings', return_value={}):
            _, _, body = self.request('/api/jobs')
        self.assertNotIn(b'private', body)
        self.assertEqual(json.loads(body)['jobs'][0]['title'], 'Serie')
        self.invoke.side_effect = [ValueError('API_KEY=private'), {'message': private}]
        for expected in [409, 200]:
            code, _, body = self.request('/api/action', {'action': 'refresh'})
            self.assertEqual(code, expected)
            self.assertNotIn(b'private', body)

    def test_csrf_origin_and_content_type_required(self):
        for headers in ({'Origin': None}, {'Origin': 'https://other.invalid'},
                        {'X-CSRF-Token': None}, {'X-CSRF-Token': 'incorrect'},
                        {'Content-Type': 'text/plain'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request('/api/action', {'action': 'refresh'}, **headers)[0], 403)
        self.assertEqual(self.request('/api/action', b'{')[0], 400)
        self.assertEqual(self.request('/api/action', b' ' * (ui.MAX_BODY+1))[0], 400)
        self.invoke.assert_not_called()

    def test_actions_and_modes_use_cli(self):
        self.invoke.return_value = {'message': 'OK', 'private': 'server-only'}
        cases = [({'action': 'refresh'}, None)]
        cases.extend(({'action': action, 'job': JOB}, JOB)
                     for action in ('dry-run', 'apply', 'restore', 'test-episodes', 'apply-episodes'))
        cases.extend(({'action': 'mode', 'mode': mode}, mode) for mode in ('manual', 'auto', 'off'))
        for fields, target in cases:
            with self.subTest(fields=fields):
                code, _, body = self.request('/api/action', fields)
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body), {'message': 'OK'})
                self.invoke.assert_called_once_with(fields['action'], target)
                self.invoke.reset_mock()

    def test_episode_recovery_exposes_only_the_flag_and_public_fields(self):
        self.invoke.return_value = {'jobs': [
            dict(job=JOB, status='blocked', episodeRecovery=True, release='', digest='private'),
            dict(job='b' * 64, status='tested', episodeRecovery=True, videos=6, extras=1),
            dict(job='c' * 64, status='blocked', episodeRecovery='private')]}
        with patch.object(ui, 'transit_bases', return_value={'sonarr': Path('/example')}), \
                patch.object(ui.ui_activity, 'snapshot', return_value={'jobs': []}), \
                patch.object(ui.ui_settings, 'read_settings', return_value={}):
            code, _, body = self.request('/api/jobs')
        self.assertEqual(code, 200)
        self.assertNotIn(b'private', body)
        blocked, tested, invalid = json.loads(body)['jobs']
        self.assertIs(blocked['episodeRecovery'], True)
        self.assertFalse(blocked.get('release'))
        self.assertIs(tested['episodeRecovery'], True)
        self.assertEqual((tested['videos'], tested['extras']), (6, 1))
        self.assertNotIn('episodeRecovery', invalid)

    def test_episode_recovery_forwards_only_action_job_and_enabled_instance(self):
        self.invoke.return_value = {'message': 'OK'}
        with patch.object(ui.ui_profiles.Profiles, 'connections', return_value={'sonarr-anime': {}}):
            for action in ('test-episodes', 'apply-episodes'):
                payload = dict(action=action, job=JOB, instance='sonarr-anime')
                for bad in (dict(payload, instance='radarr'), dict(payload, instance='sonarr-unknown'),
                            dict(payload, job='short'), dict(payload, root='/custom'),
                            dict(payload, episodeRecovery=True), dict(payload, dryRun=False)):
                    self.assertEqual(self.request('/api/action', bad)[0], 409)
                self.assertEqual(self.request('/api/action', payload, Origin=None)[0], 403)
                self.assertEqual(self.request('/api/action', payload, **{'X-CSRF-Token': None})[0], 403)
                self.invoke.assert_not_called()
                self.assertEqual(self.request('/api/action', payload)[0], 200)
                self.invoke.assert_called_once_with(action, JOB, instance='sonarr-anime')
                self.invoke.reset_mock()

    def test_ignore_and_nfos_forward_only_the_job_and_public_result(self):
        private = 'Ignoriert. NFOs: private.nfo'
        for action, message in (
                ('ignore', 'Manuell ignoriert.'),
                ('ignore', 'Ignoriert. NFOs: 24 verlinkt, 0 bereits vorhanden.'),
                ('nfos', 'Ignoriert. NFOs: 0 verlinkt, 24 bereits vorhanden.'),
                ('nfos', 'Ignoriert. NFOs: 24 geplant, 0 bereits vorhanden. Probelauf.'),
                ('nfos', private)):
            with self.subTest(message=message):
                self.invoke.return_value = {'message': message, 'private': 'server-only'}
                code, _, body = self.request('/api/action', {'action': action, 'job': JOB})
                self.assertEqual(code, 200)
                expected = 'Details im lokalen Auftragsprotokoll prüfen.' if message == private else message
                self.assertEqual(json.loads(body), {'message': expected})
                self.invoke.assert_called_once_with(action, JOB)
                self.invoke.reset_mock()

    def test_nfos_with_an_instance_never_falls_back_to_default_sonarr(self):
        payload = {'action': 'nfos', 'job': JOB, 'instance': 'sonarr-anime'}
        self.invoke.return_value = {'message': 'Ignoriert. NFOs: Keine passenden Sicherungen gefunden.'}
        with patch.object(ui.ui_profiles.Profiles, 'connections', return_value={'sonarr-anime': {}}):
            for bad in (dict(payload, instance='radarr'), dict(payload, instance='sonarr-unknown'),
                        dict(payload, job='short'), dict(payload, path='/custom'), dict(payload, dryRun=False)):
                self.assertEqual(self.request('/api/action', bad)[0], 409)
            self.invoke.assert_not_called()
            self.assertEqual(self.request('/api/action', payload)[0], 200)
        self.invoke.assert_called_once_with('nfos', JOB, instance='sonarr-anime')

    def test_ignored_job_messages_use_the_same_allowlist_as_the_log(self):
        message = 'Ignoriert. NFOs: Verknüpfung fehlgeschlagen. Auftragsprotokoll prüfen.'
        self.invoke.return_value = {'jobs': [
            {'job': JOB, 'status': 'ignored', 'message': message},
            {'job': 'b' * 64, 'status': 'ignored', 'message': 'private.nfo'}]}
        with patch.object(ui, 'transit_bases', return_value={'sonarr': Path('/example')}), \
                patch.object(ui.ui_activity, 'snapshot', return_value={'jobs': []}), \
                patch.object(ui.ui_settings, 'read_settings', return_value={}):
            code, _, body = self.request('/api/jobs')
        self.assertEqual(code, 200)
        self.assertNotIn(b'private.nfo', body)
        self.assertEqual(json.loads(body)['jobs'][0]['message'], message)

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
    @unittest.skipUnless(os.name == 'posix', 'Docker config symlinks')
    def test_published_config_path_only_for_active_version(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            release = base / 'versions' / ('1.2.0-' + 'a' * 16)
            release.mkdir(parents=True)
            (release / 'arrporter.conf').symlink_to('../../arrporter.conf')
            self.assertEqual(ui.config_root(release), release)
            (base / 'live').symlink_to('versions/' + release.name)
            self.assertEqual(ui.config_root(release), base)

    @unittest.skipUnless(os.name=='posix','Linux Bash config integration')
    def test_live_config_paths_and_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            with patch.object(ui, 'ROOT', root):
                self.assertEqual(ui.transit_bases(), {})
                (root/'config').mkdir()
                path=root/'config'/'arrporter.conf'
                path.write_text(f'API_KEY=secret\nRADARR_TRANSIT_BASE="{root}/radarr"\nSONARR_TRANSIT_BASE="{root}/sonarr"\n')
                (root/'arrporter.conf').symlink_to('config/arrporter.conf')
                self.assertEqual(ui.config_root(root),root/'config')
                self.assertEqual(ui.transit_bases(),dict(radarr=root/'radarr',sonarr=root/'sonarr'))
                path.write_text('RADARR_TRANSIT_BASE=/data/r\nSONARR_TRANSIT_BASE=/data/r/s\n')
                with self.assertRaises(RuntimeError):
                    ui.transit_bases()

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

    def test_default_and_explicit_private_binding(self):
        for value in ('0.0.0.0', '8.8.8.8', '169.254.1.1', 'not-an-address', '::1'):
            with self.assertRaises(ValueError):
                ui.Server((value, 0))
        with patch.object(ui.os, 'umask'), patch.dict(os.environ, {}, clear=True), \
                patch.object(ui, 'Server') as server, contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()), patch.object(ui.ui_settings, 'ROOT', ui.ROOT):
            for args in (['--bind', '0.0.0.0'], ['--init'], ['--port','0']):
                with patch.object(sys, 'argv',['ui',*args]), self.assertRaises(SystemExit):
                    ui.main()
            server.assert_not_called()
            with patch.object(sys, 'argv', ['ui']):
                ui.main()
            server.assert_called_with(('127.0.0.1',8781), None)
            with patch.object(sys, 'argv', ['ui','--bind','0.0.0.0','--public-host','192.168.1.100']):
                ui.main()
            server.assert_called_with(('0.0.0.0',8781),'192.168.1.100')


if __name__ == '__main__':
    unittest.main()

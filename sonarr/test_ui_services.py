"""Use a fake clock and local stubs. No credentials, uploads or network requests."""
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ui_services as services
import ui_media
import ui_profiles


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.saved = SimpleNamespace(
            version='v1', shared=dict(ui_profiles.SHARED),
            items={'radarr': dict(ui_profiles.defaults('radarr'), RADARR_URL='https://film.invalid',
                                  RADARR_API_KEY='opaque-key'),
                   'sonarr': ui_profiles.defaults('sonarr'),
                   'sonarr-anime': dict(ui_profiles.defaults('sonarr-anime'), SONARR_ENABLED=False,
                                        SONARR_URL='http://disabled.invalid', SONARR_API_KEY='secret')})
        self.now = 0
        self.enterContext(patch.object(services, 'time', SimpleNamespace(monotonic=lambda: self.now)))
        self.probe = self.enterContext(patch.object(ui_media, 'probe_connection'))
        self.monitor = services.Monitor()
        self.addCleanup(self.monitor.close)

    def statuses(self):
        return {key: item['status'] for key, item in self.monitor.snapshot()['services'].items()}

    def wait(self, ready):
        until = time.perf_counter() + 3
        while not ready():
            if time.perf_counter() >= until:
                self.fail(str(self.monitor.snapshot()))
            time.sleep(.005)

    def refresh(self):
        self.monitor.refresh(self.saved)
        self.wait(lambda: 'checking' not in self.statuses().values())

    def test_one_check_per_interval_even_for_multiple_readers(self):
        self.saved.shared.update(UPPOLLO_URL='https://upload.invalid/api/upload', API_KEY='secret')
        self.refresh()
        self.assertEqual(self.statuses(), {'radarr': 'online', 'sonarr-anime': 'disabled', 'uppollo': 'online'})
        for _ in range(10):
            report = self.monitor.snapshot()
            self.assertEqual(report['version'], 'v1')
            self.assertTrue(report['services']['radarr']['checkedAt'].endswith('Z'))
            self.assertNotIn('sonarr', report['services'])
            self.assertIsNone(report['services']['sonarr-anime']['checkedAt'])
            self.assertNotRegex(json.dumps(report), 'invalid|secret|opaque|fingerprint')
        self.now = 299
        self.saved.version = 'v2'
        self.saved.items['radarr']['RADARR_NAME'] = 'Renamed'
        self.refresh()
        self.assertEqual(self.probe.call_count, 2)
        self.now = 300
        self.assertEqual(self.statuses()['radarr'], 'stale')
        self.probe.side_effect = TimeoutError
        self.refresh()
        self.assertEqual(self.probe.call_count, 4)
        self.assertEqual(self.statuses()['radarr'], 'failed')
        self.probe.side_effect = None
        self.saved.items['sonarr-anime']['SONARR_ENABLED'] = True
        self.refresh()
        self.assertEqual(self.statuses()['sonarr-anime'], 'online')
        self.assertEqual(self.probe.call_count, 5)
        del self.saved.items['sonarr-anime']
        self.refresh()
        self.assertNotIn('sonarr-anime', self.statuses())

    def test_incomplete_services_are_neither_visible_nor_probed(self):
        self.saved.items['radarr']['RADARR_API_KEY'] = ''
        self.saved.items['sonarr-anime']['SONARR_URL'] = ''
        self.saved.shared.update(UPPOLLO_URL='http://upload.invalid/api/upload',
                                 QBIT_URL='http://qbit.invalid', QBIT_PASS='secret')
        self.refresh()
        self.assertEqual(self.statuses(), {})
        self.probe.assert_not_called()
        self.saved.shared['QBIT_USER'] = 'demo'
        self.refresh()
        self.assertEqual(self.statuses(), {'qbit': 'online'})
        self.saved.shared['QBIT_PASS'] = ''
        self.refresh()
        self.assertEqual(self.statuses(), {})
        self.assertEqual(self.probe.call_count, 1)

    def test_rejected_qbit_credentials_pause_until_corrected_or_retested(self):
        self.saved.items = {}
        self.saved.shared.update(QBIT_URL='http://qbit.invalid', QBIT_USER='test', QBIT_PASS='secret')
        self.probe.side_effect = ui_media.AccessDenied
        self.refresh()
        self.now = 600
        self.refresh()
        self.assertEqual(self.probe.call_count, 1)
        self.assertEqual(self.statuses(), {'qbit': 'auth'})
        self.saved.shared['QBIT_PASS'] = 'different'
        self.saved.version = 'v2'
        self.refresh()
        self.assertEqual(self.probe.call_count, 2)
        self.monitor.manual_result('v1', 'qbit', 'online')
        self.monitor.manual_result('v2', 'qbit', 'failed')
        self.assertEqual(self.statuses()['qbit'], 'auth')
        self.monitor.manual_result('v2', 'qbit', 'online')
        self.assertEqual(self.statuses()['qbit'], 'online')
        self.now += 300
        self.refresh()
        self.assertEqual(self.probe.call_count, 3)

    def test_inflight_result_cannot_overwrite_changed_credentials(self):
        started = threading.Event()
        release = threading.Event()

        def delayed(service, fields):
            if fields['RADARR_API_KEY'] == 'opaque-key':
                started.set()
                release.wait(5)
            else:
                raise ui_media.AccessDenied

        self.probe.side_effect = delayed
        self.addCleanup(release.set)
        self.monitor.refresh(self.saved)
        self.assertTrue(started.wait(2))
        self.assertEqual(self.statuses()['radarr'], 'checking')
        self.saved.items['radarr']['RADARR_API_KEY'] = 'new'
        self.saved.version = 'v2'
        self.refresh()
        release.set()
        self.monitor._pool.shutdown(wait=True)
        self.assertEqual(self.statuses()['radarr'], 'auth')

    def test_server_checks_without_browsers_and_reloads_after_save(self):
        with patch.object(ui_profiles, 'Profiles', return_value=self.saved):
            self.monitor.start()
            self.wait(lambda: self.statuses().get('radarr') == 'online')
            self.saved.items['radarr']['RADARR_ENABLED'] = False
            self.saved.version = 'v2'
            self.monitor.config_changed()
            self.wait(lambda: self.statuses().get('radarr') == 'disabled')
            self.assertEqual(self.probe.call_count, 1)
            self.saved.version = ''
            self.monitor.config_changed()
            self.wait(lambda: self.statuses() == {})


class ProbeTests(unittest.TestCase):
    def test_uppollo_only_checks_validation_without_upload_or_negative_login(self):
        api = ui_media.uppollo_connection_test
        fields = dict(UPPOLLO_URL='https://service.invalid/api/upload', API_KEY='demo')
        with patch.object(api, 'request', return_value=(400, api.EXPECTED)) as request:
            ui_media.probe_connection('uppollo', fields)
            request.assert_called_once_with('https://service.invalid/api/upload/check', {'APIKey': 'demo'})
            for status in (200, 400, 401, 403, 500):
                request.return_value = (status, {})
                with self.assertRaises(ui_media.AccessDenied if status in (401, 403) else ValueError):
                    ui_media.probe_connection('uppollo', fields)

    def test_manual_uppollo_distinguishes_denied_key_from_expected_control(self):
        api = ui_media.uppollo_connection_test
        fields = dict(UPPOLLO_URL='https://service.invalid/api/upload', API_KEY='demo')
        denied = (401, {'error': 'Invalid or missing API key'})
        with patch.object(api, 'request', side_effect=[denied, (400, api.EXPECTED), denied]):
            with self.assertRaises(ui_media.AccessDenied):
                ui_media.test_connection('uppollo', fields)
            self.assertIn('bestätigt', ui_media.test_connection('uppollo', fields))

    def test_rejected_login_and_unexpected_service_response(self):
        with patch.object(ui_media, '_request', return_value=(b'Fails.', None)):
            with self.assertRaises(ui_media.AccessDenied):
                ui_media.probe_connection('qbit', dict(QBIT_URL='http://qbit.invalid', QBIT_USER='test',
                                                       QBIT_PASS='demo'))
        with patch.object(ui_media, '_json') as get:
            for invalid in ({'appName': 'Radarr', 'version': '2'}, {'appName': 'Sonarr', 'version': True},
                            {'appName': 'Sonarr', 'version': ' '}, None):
                get.return_value = invalid
                with self.assertRaises(ValueError):
                    ui_media.probe_connection('sonarr', {})

"""Synthetic instance configuration. No real settings or services are used."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ui_profiles as profiles
import ui_settings


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(ui_settings, 'ROOT', self.root))
        self.enterContext(patch.dict(os.environ, UPPOLLO_CONFIG='', FILTER_CONFIG=''))
        self.shared = self.root / 'arrporter.conf'
        for file in ('arrporter.conf', 'radarr/filters.conf', 'sonarr/filters.conf'):
            path = self.root / file
            path.parent.mkdir(exist_ok=True)
            data = (profiles.ROOT / (file+'.example')).read_bytes().replace(b'\r\n', b'\n')
            path.write_bytes(data.replace(b"API_KEY=''", b"API_KEY='private-demo-key'"))
            path.chmod(0o600)
        with self.shared.open('ab') as stream:
            stream.write(b"\nCUSTOM_VARIABLE='keep me' # with comment\n")

    def send(self, op, identifier, **fields):
        return profiles.action(dict(action='profile', op=op, id=identifier, **fields,
                                    version=profiles.Profiles().version))

    def test_existing_settings_masked_and_no_side_effects(self):
        data = profiles.Profiles()
        public = data.public()
        self.assertEqual([p['id'] for p in public['items']], ['radarr', 'sonarr'])
        self.assertTrue(all(p['hasKey'] for p in public['items']))
        self.assertTrue(public['shared']['hasKey'])
        self.assertEqual(public['configuredServices'], ['radarr', 'sonarr', 'uppollo'])
        self.assertNotIn('private-demo-key', json.dumps(public))
        self.assertNotIn('CUSTOM_VARIABLE', json.dumps(public))
        self.assertFalse((self.root / 'instances').exists())
        self.assertFalse((self.root / '.backups').exists())

    def test_probes_use_saved_key_only_for_original_address(self):
        old = self.shared.read_bytes()
        with patch('ui_media.test_connection', return_value='Verbindung bestätigt.') as probe:
            self.send('test', 'radarr', values={'RADARR_API_KEY': ''})
            self.assertEqual(probe.call_args.args[1]['RADARR_API_KEY'], 'private-demo-key')
            probe.reset_mock()
            for url in ('http://other.invalid', 'http://user:pass@bad.invalid', 'file:///local',
                        'https://other.invalid?key=bad', 'http://localhost:90000'):
                with self.assertRaises(ValueError):
                    self.send('test', 'radarr', values={'RADARR_URL': url})
            probe.assert_not_called()
            self.send('test', 'sonarr-anime', values=dict(SONARR_URL='https://other.invalid',
                                                         SONARR_API_KEY='separate-key'))
            self.assertEqual(probe.call_args.args, ('sonarr', dict(SONARR_URL='https://other.invalid',
                                                                   SONARR_API_KEY='separate-key')))
            probe.side_effect = ValueError('Sonarr konnte die Verbindung nicht bestätigen.')
            with self.assertRaisesRegex(ValueError, 'Sonarr konnte'):
                self.send('test', 'sonarr')
        self.assertEqual(self.shared.read_bytes(), old)

    def test_only_saved_connection_test_updates_service_status(self):
        from ui_media import AccessDenied
        config = profiles.Profiles()
        observed = []
        def observe(*args):
            observed.append(args)
        with patch('ui_media.test_connection', return_value='OK') as probe:
            config.test('radarr', {'RADARR_API_KEY': 'different'}, observe)
            self.assertEqual(observed, [])
            config.test('radarr', {}, observe)
            for failure in (AccessDenied(), ValueError()):
                probe.side_effect = failure
                with self.assertRaises(ValueError):
                    config.test('radarr', {}, observe)
        self.assertEqual(observed, [(config.version, 'radarr', s) for s in ('online', 'auth', 'failed')])

    def test_strict_ids_and_literal_values(self):
        for identifier in ('other', 'sonarr-', 'radarr-../bad', 'sonarr-x/y', None, [], 'radarr-a\n'):
            with self.assertRaises(ValueError):
                profiles.service_of(identifier)
        for key, bad in [('RADARR_NAME', 'a\nb'), ('RADARR_DRY_RUN', 1),
                         ('CLEANUP_INTERVAL', 0), ('SRRDB_CHECK', 'true'), ('TITLE_LANGUAGE', 'xx')]:
            with self.assertRaises(ValueError):
                profiles._validate(key, bad)
        text = b"# before\nQBIT_PASS='abc' # note\n"
        password = "a' b \"$HOME\" $(echo value) " + chr(96) + ' echo ' + chr(96) + '\\'
        new = profiles._render(text, {'QBIT_PASS': password})
        self.assertTrue(new.endswith(b' # note\n'))
        self.assertEqual(profiles._parse(new)[0]['QBIT_PASS'], password)
        if os.name == 'posix':
            result = subprocess.check_output(['bash', '-eu', '-c', new.decode() + 'printf %s "$QBIT_PASS"'])
            self.assertEqual(result.decode(), password)

    @unittest.skipUnless(os.name == 'posix', 'Linux file locks')
    def test_isolated_copy_filter_edit_disable_archive(self):
        base = self.root/'instances'/'radarr-4k'
        old = self.shared.read_bytes()
        version = profiles.Profiles().version
        self.send('add','radarr-4k', name='Kino 4K', copyFrom='radarr',
                  values={'RADARR_URL':'http://radarr4k:7878', 'RADARR_API_KEY':'extra-key'})
        self.assertEqual(self.shared.read_bytes(), old)
        with self.assertRaises(ValueError):
            profiles.action(dict(op='save', id='radarr', version=version, name='Stale', values={}))
        data = profiles.Profiles()
        self.assertEqual(data.extra_bases(), {'radarr-4k':'/data/arrporter-transit/radarr-4k'})
        self.assertIn('radarr-4k', data.connections())
        self.assertNotIn('extra-key', json.dumps(data.public()))
        self.assertNotIn(b'private-demo-key', (base/'settings.conf').read_bytes())
        self.assertEqual((base/'settings.conf').stat().st_mode & 0o777, 0o600)
        self.assertTrue(os.access(base/'radarr-import-chain.sh', os.X_OK))
        filters = self.root/'radarr'/'filters.conf'
        rules = ui_settings.read_settings(['radarr-4k'])['radarr-4k']
        self.assertEqual(filters.read_bytes(), (base/'filters.conf').read_bytes())
        ui_settings.save_settings('radarr-4k', rules['version'], {'EXCLUDED_GROUPS':['SYNTHETIC']})
        self.assertNotIn(b'SYNTHETIC', filters.read_bytes())
        self.assertIn(b'SYNTHETIC', (base/'filters.conf').read_bytes())
        self.send('save', 'radarr-4k', enabled=False, name='Separat', values={'RADARR_API_KEY':''})
        self.assertNotIn('radarr-4k', profiles.Profiles().connections())
        self.assertIn(b'extra-key', (base/'settings.conf').read_bytes())
        self.assertTrue(list((base/'.backups').glob('settings.conf.*')))
        self.send('remove','radarr-4k')
        self.assertFalse(base.exists())
        self.assertTrue((base.with_name('.archived-radarr-4k')/'settings.conf').is_file())
        with self.assertRaises(ValueError):
            self.send('remove', 'radarr')
        with self.assertRaisesRegex(ValueError, 'archivierte'):
            self.send('add', 'sonarr-new', values={'SONARR_EXTRAS_ONLY':True,
                      'SONARR_TRANSIT_BASE':'/data/arrporter-transit/radarr-4k'})
        self.send('add', 'sonarr-local', values={'SONARR_EXTRAS_ONLY':True})
        with self.assertRaisesRegex(ValueError, 'API-Key'):
            self.send('save', 'sonarr-local', values={'SONARR_EXTRAS_ONLY':False})
        self.assertEqual(self.shared.read_bytes(), old)

    @unittest.skipUnless(os.name == 'posix', 'Linux path validation')
    def test_no_collisions_or_key_forwarding_and_safe_backup(self):
        old = self.shared.read_bytes()
        for fields in (dict(RADARR_URL='https://new.invalid'), dict(SONARR_API_KEY='other'),
                       dict(RADARR_NAME='a\nb'), dict(RADARR_TRANSIT_BASE='/data/torrents/upload'),
                       dict(RADARR_TRANSIT_BASE='/'), dict(RADARR_TRANSIT_BASE='/data/arrporter-transit'),
                       dict(RADARR_TRANSIT_BASE='/data/arrporter-transit/sonarr/child')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.send('save', 'radarr', values=fields)
        self.assertEqual(self.shared.read_bytes(), old)
        self.send('save','shared',values={'QBIT_PASS':'fresh', 'QBIT_USER':'demo', 'SRRDB_CHECK':False})
        with self.assertRaises(ValueError):
            self.send('save','shared',values={'QBIT_USER':'someone-else'})
        self.assertIn(b"CUSTOM_VARIABLE='keep me' # with comment", self.shared.read_bytes())
        backup, = list((self.root/'.backups').glob('arrporter.conf.*'))
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(backup.read_bytes(), old)
        (self.root/'instances').symlink_to(self.root/'radarr')
        self.assertFalse(profiles.Profiles().editable)
        with self.assertRaises(ValueError):
            self.send('add','sonarr-bad', name='Bad', values={'SONARR_EXTRAS_ONLY':True})
        self.assertFalse((self.root/'radarr'/'sonarr-bad').exists())

"""Offline contract, round-trip and permission tests for the HTTP settings editor."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ui_settings as ui


EXAMPLES = Path(__file__).resolve().parents[1]


class SettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(ui, 'ROOT', self.root))
        self.enterContext(patch.dict(os.environ, {'UPPOLLO_CONFIG': '', 'FILTER_CONFIG': ''}))
        self.general = self.root / 'arrporter.conf'
        self.radarr = self.root / 'radarr' / 'filters.conf'
        self.sonarr = self.root / 'sonarr' / 'filters.conf'
        for path in self.general, self.radarr, self.sonarr:
            path.parent.mkdir(exist_ok=True)
            template = (EXAMPLES / path.relative_to(self.root)).with_suffix('.conf.example')
            path.write_bytes(template.read_bytes().replace(b'\r\n', b'\n'))
            path.chmod(0o640)

    def test_examples_are_readable_but_never_export_secrets(self):
        self.general.write_bytes(self.general.read_bytes().replace(b"API_KEY=''", b"API_KEY='secret-key'"))
        result = ui.read_settings()
        encoded = json.dumps(result)
        for word in ('secret-key', 'API_KEY', 'QBIT_PASS', 'http://', '/data/', 'SONARR_PACK_RECOVERY"'):
            self.assertNotIn(word, encoded)
        self.assertTrue(result['general']['values']['SONARR_DRY_RUN'])
        for app in ('radarr', 'sonarr'):
            rules = result[app]['values']
            self.assertTrue(rules['ALLOWED_TAGS']['HDR10+'])
            self.assertFalse(rules['ALLOWED_RESOLUTIONS']['720p'])
            self.assertEqual(rules['EXCLUDED_GROUPS'], ['FuN', 'FUN-Low'])
            self.assertEqual(rules['NFO_REQUIRED_GROUPS'], [])
            self.assertEqual(rules['EXCLUDED_INDEXERS'], [])

    def test_literal_general_values_missing_defaults_comments_and_migrated_escapes(self):
        text = ("# DRY_RUN\nexport RADARR_DRY_RUN='true' # trial\n# SONARR_AUTO_CLEANUP=false\n"
                "SONARR_PACK_RECOVERY=manual\nQBIT_PASS=secret\\!\\$\\ spaces\nUNRELATED='çafé'\n"
                'CLEANUP_INTERVAL="600"')
        result = ui._render(text, True, dict(RADARR_DRY_RUN=False, SONARR_AUTO_CLEANUP=True,
                                            CLEANUP_INTERVAL=25, SONARR_PACK_RECOVERY_DELAY=60))
        self.assertEqual(result, text.replace("'true'", "'false'").replace('"600"', '"25"')
                         + '\nSONARR_AUTO_CLEANUP=true\nSONARR_PACK_RECOVERY_DELAY=60\n')
        self.assertEqual(ui._render(result, True, dict(CLEANUP_INTERVAL=25)), result)

    def test_filter_write_preserves_comments_and_other_groups(self):
        text = ('declare -A ALLOWED_RESOLUTIONS=([1080p]=true [720p]=false)\n'
                'declare -A ALLOWED_TAGS=()\nALLOWED_TAGS["HDR10+"]="true" # first\n'
                'ALLOWED_TAGS["HDR"]="false" # second\n# ALLOWED_TAGS["X"]="true"\n'
                'EXCLUDED_GROUPS=("demo" "Alice") # examples\nNFO_REQUIRED_GROUPS=(\n'
                '   # "test"\n)\nEXCLUDED_INDEXERS=()\nMY_OWN_SETTING="retained"\n')
        changes = dict(ALLOWED_RESOLUTIONS={'1080p': False, '2160p': True},
                       ALLOWED_TAGS={'HDR10+': False, 'CAM': False},
                       EXCLUDED_GROUPS=['demo', 'Bob', 'Carol'], NFO_REQUIRED_GROUPS=['Group.X'],
                       EXCLUDED_INDEXERS=['Indexer (Prowlarr)', 'example.invalid'])
        result = ui._render(text, False, changes)
        self.assertEqual(ui._parse(result, False)[0], changes)
        self.assertIn('ALLOWED_TAGS["HDR10+"]="false" # first', result)
        self.assertIn('# second\n', result)
        self.assertIn('# ALLOWED_TAGS["X"]="true"', result)
        self.assertIn('   # "test"', result)
        self.assertIn('MY_OWN_SETTING="retained"', result)
        self.assertEqual(ui._render(result, False, changes), result)
        if os.name == 'posix':
            # Fixed data authored by this test only.
            subprocess.run(['bash', '-eu', '-c', result + '''
                [[ ${ALLOWED_TAGS[HDR10+]} == false && ${ALLOWED_RESOLUTIONS[2160p]} == true ]]
                [[ ${EXCLUDED_GROUPS[2]} == Carol && ${NFO_REQUIRED_GROUPS[0]} == Group.X ]]
                [[ ${EXCLUDED_INDEXERS[0]} == 'Indexer (Prowlarr)' ]]
            '''], check=True)

    def test_invalid_input_rejected_without_shell_or_diagnostics_containing_values(self):
        for bad in ['\u0000', 'a;b', '$(id)', '\x60id\x60', '$USER', '../a', '*', "a'", 'a\nb', 'a\tb',
                    'foo"]=true', 'http://secret', 'a"b', None, False, 32, '']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ui._render('', False, {'EXCLUDED_GROUPS': [bad]})
        for payload in [
                {'QBIT_PASS': 'secret'}, {'API_KEY': ''}, {'SONARR_PACK_RECOVERY': 'auto'},
                {'SONARR_DRY_RUN': 0}, {'SONARR_DRY_RUN': 'false'}, {'CLEANUP_INTERVAL': 9},
                {'CLEANUP_INTERVAL': 86401}, {'SONARR_PACK_RECOVERY_DELAY': 59}, {}, []]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                ui._render('', True, payload)
        for payload in [
                {'ALLOWED_TAGS': {'tag': 0}}, {'ALLOWED_RESOLUTIONS': {'360p': False}},
                {'EXCLUDED_GROUPS': ['FuN', 'fun']}, {'EXCLUDED_INDEXERS': ['valid', ' bad ']},
                {'NFO_REQUIRED_GROUPS': {}}, {'ALLOWED_TAGS': {'bad]': True}}, {'ALIEN': ['x']}]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                ui._render('', False, payload)

    def test_unknown_dynamic_or_ambiguous_documents_are_inert(self):
        for bad in (b'SONARR_DRY_RUN=$(echo secret)', b'if true; then\nSONARR_DRY_RUN=true\nfi\n',
                    b'SONARR_DRY_RUN=true\nSONARR_DRY_RUN=false', b'API_KEY=secret\xff',
                    b'QBIT_PASS="secret$NAME"', b'CLEANUP_INTERVAL=01234567789', b'SONARR_DRY_RUN=true\r\n'):
            self.general.write_bytes(bad)
            result = ui.read_settings()['general']
            self.assertFalse(result['editable'])
            self.assertEqual(result['values'], {})
            self.assertNotIn('secret', json.dumps(result))
        for bad in ('EXCLUDED_GROUPS=("$(false)")', 'EXCLUDED_GROUPS=($GROUPS)', 'ALLOWED_TAGS[X]=true',
                    'declare -A ALLOWED_TAGS=()\nALLOWED_TAGS[X]=true\nALLOWED_TAGS[X]=false',
                    'EXCLUDED_INDEXERS=("https://tracker.invalid/?token=secret")', 'EXCLUDED_GROUPS=("X"'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ui._parse(bad, False)

    def test_honors_external_filter_and_handles_missing_files(self):
        self.general.write_bytes(b"RADARR_FILTER_CONFIG='/outside/private/path'\n")
        result = ui.read_settings()
        self.assertFalse(result['radarr']['editable'])
        self.assertNotIn('/outside', json.dumps(result))
        self.assertEqual(result['radarr']['values'], {})
        self.assertTrue(result['sonarr']['values'])
        self.sonarr.unlink()
        self.assertEqual(ui.read_settings()['sonarr']['values'], {})
        for section in ('../etc', 'SONARR', 'config', None, []):
            with self.assertRaises(ValueError):
                ui.save_settings(section, '', {})

    @unittest.skipUnless(os.name == 'posix', 'Unix permissions, symlinks and hardlinks')
    def test_refuse_readonly_and_redirected_settings(self):
        self.general.chmod(0o400)
        result = ui.read_settings()['general']
        self.assertFalse(result['editable'])
        self.assertTrue(result['values'])
        with self.assertRaises(ValueError):
            ui.save_settings('general', result['version'], {'XREL_CHECK': False})
        backup = self.general.rename(self.root / 'private')
        for link in (os.link, os.symlink):
            link(backup, self.general)
            with self.assertRaises(ValueError):
                ui.save_settings('general', result['version'], {'XREL_CHECK': False})
            self.assertEqual(ui.read_settings()['general']['values'], {})
            self.general.unlink()
        self.sonarr.parent.rename(self.root / 'hidden')
        self.sonarr.parent.symlink_to(self.root / 'hidden')
        self.assertEqual(ui.read_settings()['sonarr']['values'], {})

    @unittest.skipUnless(os.name == 'posix', 'Unix file locks')
    def test_atomic_save_and_optimistic_version_checks(self):
        result = ui.read_settings()
        before = self.general.read_bytes()
        new = {'SONARR_DRY_RUN': False}
        version = result['general']['version']
        self.assertTrue(ui.save_settings('general', version, new)['message'])
        # Only the assignment changes. The example comment mentions the same literal.
        original = b'\nSONARR_DRY_RUN=true\n'
        self.assertEqual(before.count(original), 1)
        self.assertEqual(self.general.read_bytes(), before.replace(original, b'\nSONARR_DRY_RUN=false\n'))
        self.assertEqual(self.general.stat().st_mode & 0o777, 0o640)
        with self.assertRaises(ValueError):
            ui.save_settings('general', version, new)
        self.assertFalse(ui.read_settings()['general']['values']['SONARR_DRY_RUN'])
        self.assertTrue(ui.save_settings('sonarr', result['sonarr']['version'], {'EXCLUDED_GROUPS': []}))
        self.assertEqual(ui.read_settings()['sonarr']['values']['EXCLUDED_GROUPS'], [])
        self.assertEqual(result['radarr'], ui.read_settings()['radarr'])

    @unittest.skipUnless(os.name == 'posix', 'Unix file locks')
    def test_external_change_during_save_and_failure_leave_no_temporary_file(self):
        version = ui.read_settings()['general']['version']
        payload = {'SONARR_AUTO_CLEANUP': True}
        with patch.object(os, 'replace', side_effect=OSError('secret')):
            with self.assertRaises(ValueError) as error:
                ui.save_settings('general', version, payload)
            self.assertNotIn('secret', str(error.exception))
        def external(_fd):
            self.general.write_bytes(b"QBIT_PASS='changed'\n")
        with patch.object(os, 'fsync', side_effect=external), self.assertRaises(ValueError):
            ui.save_settings('general', version, payload)
        self.assertEqual(self.general.read_bytes(), b"QBIT_PASS='changed'\n")
        self.assertEqual(list(self.root.glob('.arrporter-*.conf')), [])


if __name__ == '__main__':
    unittest.main()

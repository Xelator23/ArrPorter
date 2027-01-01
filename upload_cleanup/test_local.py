"""Exercise native orchestration with real logs/states and stubbed cleanup actions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux shell integration')
class LocalCleanupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        repo = Path(__file__).resolve().parents[1]
        self.cleanup = self.root / 'upload_cleanup'
        self.cleanup.mkdir()
        scripts = self.root / 'scripts'
        scripts.mkdir()
        for name in ('load-config.sh', 'select-service.sh'):
            shutil.copyfile(repo / 'scripts' / name, scripts / name)
        shutil.copyfile(repo / 'upload_cleanup/run-local.sh', self.cleanup / 'run-local.sh')
        self.logs = self.root / 'logs'
        self.logs.mkdir()
        self.transit = self.root / 'transit'
        self.calls = self.root / 'calls'
        self.duplicate_log = self.root / 'duplicate-log'
        self.env = dict(os.environ, CALLS=str(self.calls), DUPLOG=str(self.duplicate_log))
        self.env.pop('ARRPORTER_CLEANUP_LOCAL', None)
        self.env.pop('ARRPORTER_CLEANUP_LOCK', None)
        self.env.pop('UPPOLLO_CONFIG', None)
        self.job = 'a' * 64
        self.path = '/data/transit/Release with spaces'
        self.record = {
            'status': 'accepted_unverified', 'path': self.path,
            'submittedAt': '2026-01-01T10:00:00Z', 'updatedAt': '2026-01-01T10:00:02Z',
        }
        config = (
            f"RADARR_TRANSIT_BASE='{self.transit / 'radarr'}'\n"
            f"SONARR_TRANSIT_BASE='{self.transit / 'sonarr'}'\n"
            f"UPPOLLO_LOG_DIR='{self.logs}'\n"
        )
        (self.root / 'arrporter.conf').write_text(config)
        self.logfile = self.logs / 'upPollo_api_2026-01-01.log'
        self.logfile.write_text(
            f'time=2026-01-01T10:00:01Z level=INFO msg="New Upload: {self.path}"\n'
            'time=2026-01-01T10:02:00Z level=INFO msg="Upload processed successfully"\n'
        )
        for app in ('radarr', 'sonarr'):
            folder = self.cleanup / app
            folder.mkdir()
            for name in ('auto-cleanup-unraid.sh', 'uppollo-completions.awk'):
                shutil.copyfile(repo / 'upload_cleanup' / app / name, folder / name)
            (folder / 'cleanup-confirmed.sh').write_text(
                '#!/bin/bash\nset -eu\n'
                'cat >/dev/null\n'
                'printf "%s|%s|%s\\n" "$1" "$2" "$CLEANUP_CONFIRMATION" >> "$CALLS"\n'
                'exit "${MOCK_CLEANUP_EXIT:-0}"\n'
            )
            (folder / 'cleanup-duplicates.sh').write_text(
                '#!/bin/bash\nset -eu\ncat > "$DUPLOG"\n'
                'printf "dupe|%s\\n" "$1" >> "$CALLS"\n'
            )
            state = self.transit / app / '_state'
            state.mkdir(parents=True)
            (state / (self.job + '.json')).write_text(json.dumps(self.record))
        # A local pass must never invoke Docker even when an executable exists.
        commands = self.root / 'bin'
        commands.mkdir()
        docker = commands / 'docker'
        docker.write_text('#!/bin/bash\necho "Unexpected Docker invocation" >&2\nexit 99\n')
        docker.chmod(0o755)
        self.env['PATH'] = str(commands) + os.pathsep + self.env['PATH']

    def run_pass(self, app, mode='--check'):
        self.calls.unlink(missing_ok=True)
        return subprocess.run(['bash', str(self.cleanup / 'run-local.sh'), app, mode],
                              env=self.env, text=True, capture_output=True)

    def test_check_and_apply_use_local_workers_and_log_confirmation(self):
        for app in ('radarr', 'sonarr'):
            for mode, expected in (('--check', '--check'), ('--apply', '--apply-confirmed')):
                with self.subTest(app=app, mode=mode):
                    result = self.run_pass(app, mode)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn(f'{expected}|{self.job}|uppollo_log', self.calls.read_text())
                    self.assertIn(f'dupe|{mode}', self.calls.read_text())
                    self.assertEqual(self.duplicate_log.read_text(), self.logfile.read_text())

    def test_pending_is_preserved_and_cleanup_failure_is_reported(self):
        self.logfile.write_text(
            f'time=2026-01-01T10:00:01Z level=INFO msg="New Upload: {self.path}"\n'
        )
        for app in ('radarr', 'sonarr'):
            result = self.run_pass(app, '--apply')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('PENDING:', result.stdout)
            self.assertEqual(self.calls.read_text(), 'dupe|--apply\n')
        self.logfile.write_text(
            f'time=2026-01-01T10:00:01Z level=INFO msg="New Upload: {self.path}"\n'
            'time=2026-01-01T10:02:00Z level=INFO msg="Upload processed successfully"\n'
        )
        self.env['MOCK_CLEANUP_EXIT'] = '1'
        for app in ('radarr', 'sonarr'):
            result = self.run_pass(app, '--apply')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Cleanup-Prüfung fehlgeschlagen', result.stdout)

    def test_missing_logs_stop_before_cleanup(self):
        self.logfile.unlink()
        result = self.run_pass('radarr', '--apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_named_instance_reloads_its_own_scope_in_nested_cleanup(self):
        for app in ('radarr', 'sonarr'):
            identity = app + '-4k'
            profile = self.root / 'instances' / identity
            profile.mkdir(parents=True)
            settings = profile / 'settings.conf'
            base = self.transit / identity
            settings.write_text(f"{app.upper()}_TRANSIT_BASE='{base}'\n")
            self.env['ARRPORTER_INSTANCE'] = identity
            result = self.run_pass(app)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.calls.read_text(), 'dupe|--check\n')
            self.assertTrue((base / '_state/.auto-cleanup.lock').exists())
            (base / '_state' / (self.job + '.json')).write_text(json.dumps(self.record))
            result = self.run_pass(app)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f'--check|{self.job}|uppollo_log', self.calls.read_text())
            with settings.open('a') as stream:
                stream.write(f'{app.upper()}_ENABLED=false\n')
            result = self.run_pass(app, '--apply')
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.calls.exists())

    def test_v122_requires_correlated_core_and_background_completion(self):
        log = (
            f'time=2026-01-01T10:00:01Z level=PROGRESS msg="New Upload: {self.path}" upload_id=3a79370f endpoint=/api/upload\n'
            f'time=2026-01-01T10:00:01Z level=INFO msg="upload started" upload_id=3a79370f endpoint=/api/upload path="{self.path}" trackers=[RocketHD]\n'
            'time=2026-01-01T10:01:00Z level=PROGRESS msg="Screenshots for torrent 123 on RocketHD follow in the background, the result goes to the log" upload_id=3a79370f endpoint=/api/upload\n'
            'time=2026-01-01T10:02:00Z level=INFO msg="upload finished" upload_id=3a79370f endpoint=/api/upload outcome=success\n'
        )
        self.logfile.write_text(log)
        for app in ('radarr', 'sonarr'):
            result = self.run_pass(app, '--apply')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('PENDING:', result.stdout)
            self.assertEqual(self.calls.read_text(), 'dupe|--apply\n')
        self.logfile.write_text(log +
            'time=2026-01-01T10:03:00Z level=PROGRESS msg="Screenshots added to torrent 123 on RocketHD" upload_id=3a79370f endpoint=/api/upload status=success\n')
        for app in ('radarr', 'sonarr'):
            for mode, expected in (('--check', '--check'), ('--apply', '--apply-confirmed')):
                result = self.run_pass(app, mode)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f'{expected}|{self.job}|uppollo_log', self.calls.read_text())
                self.assertIn('LOG CONFIRMED:', result.stdout)

    def test_multiple_jobs_keep_their_state_input(self):
        second = dict(self.record, path=self.path + ' second',
                      submittedAt='2026-01-01T10:02:01Z', updatedAt='2026-01-01T10:02:02Z')
        for app in ('radarr', 'sonarr'):
            (self.transit / app / '_state' / ('b' * 64 + '.json')).write_text(json.dumps(second))
        with self.logfile.open('a') as log:
            log.write(
                f'time=2026-01-01T10:02:02Z level=INFO msg="New Upload: {second["path"]}"\n'
                'time=2026-01-01T10:03:00Z level=INFO msg="Upload processed successfully"\n'
            )
        for app in ('radarr', 'sonarr'):
            result = self.run_pass(app, '--apply')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            calls = self.calls.read_text()
            self.assertIn(self.job, calls)
            self.assertIn('b' * 64, calls)

    def test_automatic_cycle_rechecks_enabled_dry_run_and_transit(self):
        self.env.update(ARRPORTER_AUTOMATIC='true',
                        ARRPORTER_EXPECTED_TRANSIT=str(self.transit / 'radarr'))
        result = self.run_pass('radarr', '--apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls.exists())
        with (self.root / 'arrporter.conf').open('a') as config:
            config.write('RADARR_AUTO_CLEANUP=true\nRADARR_DRY_RUN=false\n')
        result = self.run_pass('radarr', '--apply')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.env['ARRPORTER_EXPECTED_TRANSIT'] = str(self.root / 'wrong')
        result = self.run_pass('radarr', '--apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls.exists())

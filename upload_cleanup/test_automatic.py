import concurrent.futures
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import auto_cleanup as automatic


class WorkerTaskTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(__file__).resolve().parent
        self.scan = ['bash', str(automatic.ROOT / 'sonarr' / 'sonarr-uppollo.sh'), '--recovery', 'scan']
        self.config = dict(base=self.base, cleanup=False, recovery='manual', logs=None)
        self.logger = MagicMock()
        self.stopped = threading.Event()

    def test_only_published_workers_follow_live_and_never_as_root(self):
        with patch.object(automatic, 'ROOT', self.base / 'standalone'), \
             patch.object(os, 'readlink', side_effect=AssertionError):
            self.assertIsNone(automatic.next_worker())
        release = self.base / 'versions' / ('1.2.0-' + 'a' * 16)
        with patch.object(automatic, 'ROOT', release), patch.object(os, 'geteuid', return_value=0, create=True):
            with self.assertRaisesRegex(ValueError, 'Root'):
                automatic.settings('radarr')
            with self.assertRaisesRegex(ValueError, 'Root'):
                automatic.next_worker()
        with patch.object(automatic, 'ROOT', release), patch.object(os, 'geteuid', return_value=99, create=True), \
             patch.object(os, 'readlink', return_value='../versions/1.2.1-' + 'b' * 16):
            with self.assertRaisesRegex(ValueError, 'Link'):
                automatic.next_worker()

    def test_failed_worker_exec_restores_lock_flag(self):
        with tempfile.TemporaryFile() as lock, patch.object(os, 'execve', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                automatic.switch_worker(self.base / 'worker.py', 'sonarr', self.base, lock.fileno())
            self.assertFalse(os.get_inheritable(lock.fileno()))

    def test_scan_only_runs_in_sonarr_and_has_no_stale_hook_flags(self):
        old = {'SONARR_PACK_RECOVERY': 'auto', 'SONARR_PACK_RECOVERY_DELAY': '10',
               'SONARR_API_KEY': 'old', 'API_KEY': 'old', 'QBIT_PASS': 'old', 'UPPOLLO_URL': 'old',
               'SONARR_TRANSIT_BASE': '/old', 'FILTERS_JSON': 'old', 'ARRPORTER_EXPECTED_TRANSIT': '/old',
               'UPPOLLO_CONFIG': 'foreign.conf', 'sonarr_eventtype': 'Download', 'SONARR_DRY_RUN': 'false'}
        with patch.dict(os.environ, old), \
             patch.object(automatic.subprocess, 'Popen') as spawn:
            automatic.run_tasks('radarr', self.config, self.logger, self.stopped)
            automatic.run_tasks('sonarr', dict(self.config, recovery='off'), self.logger, self.stopped)
            spawn.assert_not_called()
            automatic.run_tasks('sonarr', self.config, self.logger, self.stopped)
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[0], self.scan)
            env = spawn.call_args.kwargs['env']
            self.assertEqual(env['ARRPORTER_EXPECTED_TRANSIT'], str(self.base))
            self.assertEqual(env['ARRPORTER_AUTOMATIC'], 'true')
            for name in old.keys() - {'ARRPORTER_EXPECTED_TRANSIT'}:
                self.assertNotIn(name, env)
                self.assertNotIn(name.upper(), env)

    def test_missing_logs_do_not_block_scan(self):
        config = dict(self.config, cleanup=True, recovery='auto')
        with patch.object(automatic.subprocess, 'Popen') as spawn:
            automatic.run_tasks('sonarr', config, self.logger, self.stopped)
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[0], self.scan)

    def test_child_receives_instance_only_without_inherited_credentials(self):
        for app in ('sonarr', 'radarr'):
            identity = app + '-4k'
            with patch.dict(os.environ, {'ARRPORTER_INSTANCE': identity, 'ARRPORTER_EXPECTED_TRANSIT': '/other',
                                         'SONARR_API_KEY': 'private', 'QBIT_USER': 'private',
                                         'radarr_eventtype': 'Test', 'FILTER_CONFIG': 'other',
                                         'SRRDB_CHECK': 'false'}, clear=True):
                self.assertEqual(automatic.worker_env(app), {'ARRPORTER_INSTANCE': identity})

    def test_cleanup_and_scan_share_the_right_instance(self):
        with patch.dict(os.environ, {'ARRPORTER_INSTANCE': 'sonarr-anime'}), \
             patch.object(automatic.subprocess, 'Popen') as spawn:
            automatic.run_tasks('sonarr', dict(self.config, cleanup=True, logs=self.base), self.logger, self.stopped)
            self.assertEqual(spawn.call_count, 2)
            for call in spawn.call_args_list:
                self.assertEqual(call.kwargs['env']['ARRPORTER_INSTANCE'], 'sonarr-anime')
                self.assertEqual(call.kwargs['env']['ARRPORTER_EXPECTED_TRANSIT'], str(self.base))

    def test_cleanup_failure_does_not_block_scan(self):
        config = dict(self.config, cleanup=True, recovery='auto', logs=self.base)
        failed = MagicMock()
        failed.__enter__.return_value.wait.return_value = 1
        for error in (OSError('unavailable'), failed):
            with self.subTest(error=error), patch.object(automatic.subprocess, 'Popen',
                                                         side_effect=[error, MagicMock()]) as spawn:
                automatic.run_tasks('sonarr', config, self.logger, self.stopped)
                self.assertEqual(spawn.call_args_list[0].args[0][-2:], ['sonarr', '--apply'])
                self.assertEqual(spawn.call_args_list[1].args[0], self.scan)

    def test_stop_during_cleanup_prevents_scan(self):
        config = dict(self.config, cleanup=True, recovery='auto', logs=self.base)
        with patch.object(automatic.subprocess, 'Popen') as spawn:
            spawn.return_value.__enter__.return_value.wait.side_effect = self.stopped.set
            automatic.run_tasks('sonarr', config, self.logger, self.stopped)
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[0][-1], '--apply')


@unittest.skipUnless(sys.platform == 'linux', 'Detached cleanup uses Linux file locks')
class AutomaticTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.base = self.root / 'transit'
        (self.base / '_state').mkdir(parents=True)
        (self.base / '_logs').mkdir()
        logs = self.root / 'uppollo-logs'
        logs.mkdir()
        self.config = dict(enabled=True, cleanup=True, recovery='off', base=self.base, interval=600, logs=logs)

    def test_hook_pins_physical_folder_and_refuses_root(self):
        release = self.root / 'versions' / ('1.2.0-' + 'a' * 16)
        live = self.root / 'live'
        live.symlink_to(release.relative_to(self.root))
        (release / 'scripts').mkdir(parents=True)
        (release / 'VERSION').write_text('1.2.0\n')
        (release / 'scripts/load-config.sh').write_text('echo "$HERE $PYTHONDONTWRITEBYTECODE"; exit 0\n')
        (release / 'radarr').mkdir()
        (release / 'radarr/radarr_move_extras.sh').write_text('exit 0\n')
        (release / 'radarr/radarr-uppollo.sh').write_text('echo "${0%/*} $PYTHONDONTWRITEBYTECODE"\n')
        (release / 'sonarr').mkdir()
        for path in ('sonarr/sonarr-uppollo.sh', 'radarr/radarr-import-chain.sh'):
            shutil.copyfile(automatic.ROOT / path, release / path)
            command = ['bash', str(live / path)]
            self.assertEqual(subprocess.check_output([*command, '--version'], text=True).strip(), 'ArrPorter v1.2.0')
            result = subprocess.run(command, env={**os.environ, 'radarr_eventtype': 'Test'},
                                    capture_output=True, text=True)
            if os.geteuid() == 0:
                self.assertEqual(result.returncode, 1)
                self.assertIn('Root', result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f'{(release / path).parent} 1')

    @unittest.skipIf(getattr(os, 'geteuid', lambda: 0)() == 0, 'Published hooks require a service user')
    def test_published_worker_switches_between_runs_retaining_pid_and_lock(self):
        old = self.root / 'versions' / ('1.2.0-' + 'a' * 16)
        new = self.root / 'versions' / ('1.2.1-' + 'b' * 16)
        for folder in (old.parent, old, new, new / 'scripts'):
            folder.mkdir(mode=0o700)
        live = self.root / 'live'
        live.symlink_to(old.relative_to(self.root))
        (new / 'arrporter.conf').symlink_to('../../arrporter.conf')
        (new / 'VERSION').write_text('1.2.1\n')
        worker = new / 'scripts/auto_cleanup.py'
        worker.write_text('''
import fcntl, json, os, sys
from pathlib import Path
lock = Path(sys.argv[4]) / '_state' / '.auto-cleanup-daemon.lock'
with lock.open('r+') as another:
    try:
        fcntl.flock(another, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps([os.getpid(), sys.argv[1:-1], os.fstat(int(sys.argv[-1])).st_ino]))
    else:
        raise AssertionError('Daemon lock lost during handoff')
''')
        code = '''
import sys, auto_cleanup as a
old, new, base = map(a.Path, sys.argv[1:])
a.ROOT = old
a.settings = lambda app: dict(enabled=True, base=base, interval=0)
def run_once(app, config, logger, stopped):
    live = old.parent.parent / 'live'
    assert live.resolve() == old
    live.unlink()
    live.symlink_to(new.relative_to(live.parent))
a.run_tasks = run_once
a.run('sonarr', base)
'''
        command = [sys.executable, '-B', '-c', code, str(old), str(new), str(self.base)]
        with subprocess.Popen(command, cwd=automatic.ROOT / 'scripts', stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            try:
                output, error = process.communicate(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
            self.assertEqual(process.returncode, 0, error)
            pid, arguments, inode = json.loads(output)
            self.assertEqual(pid, process.pid)
            self.assertEqual(arguments, ['sonarr', 'run', '--expected-transit', str(self.base), '--lock-fd'])
            self.assertEqual(inode, (self.base / '_state/.auto-cleanup-daemon.lock').stat().st_ino)
        with patch.object(automatic, 'ROOT', old):
            worker.chmod(0o666)
            with self.assertRaisesRegex(ValueError, 'Versionsdatei'):
                automatic.next_worker()
            worker.unlink()
            worker.symlink_to(automatic.__file__)
            with self.assertRaisesRegex(ValueError, 'Versionsdatei'):
                automatic.next_worker()

    def setup_loader(self):
        repo = Path(__file__).resolve().parents[1]
        (self.root / 'scripts').mkdir()
        for app in ('radarr', 'sonarr'):
            (self.root / 'upload_cleanup' / app).mkdir(parents=True)
        for name in ('load-config.sh', 'select-service.sh'):
            shutil.copyfile(repo / 'scripts' / name, self.root / 'scripts' / name)

    def test_shared_settings_use_service_flags_without_exposing_credentials(self):
        self.setup_loader()
        (self.root / 'arrporter.conf').write_text(
            f"RADARR_TRANSIT_BASE='{self.base}'\n"
            f"SONARR_TRANSIT_BASE='{self.root / 'sonarr'}'\n"
            f"UPPOLLO_LOG_DIR='{self.config['logs']}'\n"
            "RADARR_DRY_RUN=false\nRADARR_AUTO_CLEANUP=true\n"
            "QBIT_PASS='test-only secret'\nCLEANUP_INTERVAL=600\n"
        )
        with patch.object(automatic, 'ROOT', self.root):
            self.assertEqual(automatic.settings('radarr'), self.config)
            self.assertFalse(automatic.settings('sonarr')['enabled'])

    def test_shared_recovery_flags_and_start_without_log_mount(self):
        self.setup_loader()
        conf = self.root / 'arrporter.conf'
        live = f"SONARR_TRANSIT_BASE='{self.base}'\nSONARR_DRY_RUN=false\n"
        with patch.object(automatic, 'ROOT', self.root), \
             patch.dict(os.environ, {'SONARR_PACK_RECOVERY': 'auto', 'SONARR_API_KEY': 'old', 'QBIT_PASS': 'old'}):
            for text, cleanup, mode in (
                ('', False, 'manual'),
                ('SONARR_PACK_RECOVERY=auto', False, 'auto'),
                ('SONARR_PACK_RECOVERY=off', False, 'off'),
                ('SONARR_AUTO_CLEANUP=true\nSONARR_PACK_RECOVERY=off', True, 'off'),
                ('SONARR_EXTRAS_ONLY=true\nSONARR_PACK_RECOVERY=auto', False, 'off'),
                ('SONARR_DRY_RUN=true\nSONARR_AUTO_CLEANUP=true\nSONARR_PACK_RECOVERY=auto', False, 'off'),
            ):
                with self.subTest(config=text):
                    conf.write_text(live + text + '\n')
                    config = automatic.settings('sonarr')
                    self.assertEqual(config['cleanup'], cleanup)
                    self.assertEqual(config['recovery'], mode)
                    self.assertEqual(config['enabled'], cleanup or mode != 'off')
            conf.write_text(live + 'SONARR_PACK_RECOVERY=unknown\n')
            with self.assertRaisesRegex(ValueError, 'SONARR_PACK_RECOVERY'):
                automatic.settings('sonarr')
            conf.write_text(live)
            config = automatic.settings('sonarr')
            with patch.object(automatic, 'settings', return_value=config), \
                 patch.object(automatic.subprocess, 'Popen') as process:
                self.assertIn('gestartet', automatic.start('sonarr', self.base))
                process.assert_called_once()
                env = process.call_args.kwargs['env']
                self.assertNotIn('SONARR_API_KEY', env)
                self.assertNotIn('QBIT_PASS', env)

    def test_profile_selection_and_disabling_on_worker_reload(self):
        self.setup_loader()
        (self.root / 'arrporter.conf').write_text(
            f"SONARR_TRANSIT_BASE='{self.root / 'default'}'\n"
            "SONARR_DRY_RUN=false\nSONARR_AUTO_CLEANUP=false\nSONARR_PACK_RECOVERY=auto\n"
        )
        profile = self.root / 'instances/sonarr-anime/settings.conf'
        profile.parent.mkdir(parents=True)
        settings = f"SONARR_TRANSIT_BASE='{self.base}'\nSONARR_DRY_RUN=false\nSONARR_AUTO_CLEANUP=true\n"
        with patch.object(automatic, 'ROOT', self.root), \
             patch.dict(os.environ, {'ARRPORTER_INSTANCE': 'sonarr-anime'}):
            profile.write_text(settings)
            config = automatic.settings('sonarr')
            self.assertEqual(config['base'], self.base)
            self.assertTrue(config['cleanup'])
            self.assertEqual(config['recovery'], 'manual')
            profile.write_text(settings + 'SONARR_ENABLED=false\n')
            self.assertFalse(automatic.settings('sonarr')['enabled'])
            profile.unlink()
            with self.assertRaises(ValueError):
                automatic.settings('sonarr')

    def test_simultaneous_starts_detach_one_process_and_release_import_locks(self):
        # A real child proves close_fds/pass_fds behavior, not just argument spelling.
        report = self.root / 'child-fds.json'
        child_code = '''
import json, os, sys, time
from pathlib import Path
paths = []
for fd in Path('/proc/self/fd').iterdir():
    try:
        paths.append(os.readlink(fd))
    except OSError:
        pass
report = Path(sys.argv[1])
temporary = report.with_suffix('.tmp')
temporary.write_text(json.dumps(paths))
temporary.replace(report)
time.sleep(30)
'''
        real_popen = subprocess.Popen
        processes = []

        def spawn(command, **kwargs):
            self.assertTrue(kwargs['start_new_session'])
            self.assertTrue(kwargs['close_fds'])
            self.assertEqual(len(kwargs['pass_fds']), 1)
            process = real_popen([sys.executable, '-c', child_code, str(report)], **kwargs)
            processes.append(process)
            return process

        import_lock = self.root / 'import.lock'
        with import_lock.open('w') as stream:
            os.set_inheritable(stream.fileno(), True)
            barrier = threading.Barrier(2)

            def start():
                barrier.wait(timeout=5)
                return automatic.start('radarr', self.base)

            try:
                with patch.object(automatic, 'settings', return_value=self.config), \
                     patch.object(automatic.subprocess, 'Popen', side_effect=spawn):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        futures = [pool.submit(start) for _ in range(2)]
                        results = [future.result(timeout=5) for future in futures]
                self.assertEqual(len(processes), 1)
                self.assertEqual(sum('gestartet' in result for result in results), 1)
                self.assertEqual(sum('läuft bereits' in result for result in results), 1)
                deadline = time.monotonic() + 5
                while not report.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                paths = json.loads(report.read_text())
                self.assertNotIn(str(import_lock), paths)
                self.assertIn(str(self.base / '_state' / '.auto-cleanup-daemon.lock'), paths)
                self.assertIsNone(automatic.acquire(self.base))
            finally:
                for process in processes:
                    process.terminate()
                    process.wait(timeout=5)
        fd = automatic.acquire(self.base)
        self.assertIsNotNone(fd)
        os.close(fd)

    def test_failure_is_retried_and_disabling_configuration_stops_worker(self):
        failed = MagicMock()
        failed.__enter__.return_value = failed
        failed.stdout = io.StringIO('ERROR: temporary qBittorrent failure\n')
        failed.wait.return_value = 1
        successful = MagicMock()
        successful.__enter__.return_value = successful
        successful.stdout = io.StringIO('CLEANED: verified transit\n')
        successful.wait.return_value = 0
        stopped = MagicMock()
        stopped.is_set.return_value = False
        disabled = {**self.config, 'enabled': False}
        with patch.object(automatic, 'settings', side_effect=[self.config, self.config, self.config, disabled]), \
             patch.object(automatic.subprocess, 'Popen', side_effect=[failed, successful]) as process, \
             patch.object(automatic.threading, 'Event', return_value=stopped), \
             patch.object(automatic.signal, 'signal'):
            automatic.run('sonarr', self.base)
        self.assertEqual(process.call_count, 2)
        self.assertEqual(stopped.wait.call_count, 2)
        for call in process.call_args_list:
            self.assertEqual(call.args[0][-2:], ['sonarr', '--apply'])
            self.assertTrue(call.kwargs['close_fds'])
            self.assertEqual(call.kwargs['env']['ARRPORTER_EXPECTED_TRANSIT'], str(self.base))
        log = (self.base / '_logs' / 'cleanup.log').read_text(encoding='utf-8')
        self.assertIn('Cleanup-Lauf fehlgeschlagen', log)
        self.assertIn('CLEANED: verified transit', log)
        self.assertIn('Worker beendet', log)
        fd = automatic.acquire(self.base)
        self.assertIsNotNone(fd)
        os.close(fd)

    def test_disabled_start_and_mismatched_import_path_do_not_spawn(self):
        with patch.object(automatic, 'settings', return_value={**self.config, 'enabled': False}), \
             patch.object(automatic.subprocess, 'Popen') as process:
            self.assertIn('deaktiviert', automatic.start('radarr', self.base))
            process.assert_not_called()
        with patch.object(automatic, 'settings', return_value=self.config), \
             patch.object(automatic.subprocess, 'Popen') as process:
            with self.assertRaisesRegex(ValueError, 'verschiedene Transitpfade'):
                automatic.start('radarr', self.root / 'other')
            process.assert_not_called()


if __name__ == '__main__':
    unittest.main()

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
if sys.platform == 'linux':
    import auto_cleanup as automatic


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
        self.config = dict(enabled=True, base=self.base, interval=600, logs=logs)

    def test_shared_settings_use_service_flags_without_exposing_credentials(self):
        repo = Path(__file__).resolve().parents[1]
        (self.root / 'scripts').mkdir()
        for app in ('radarr', 'sonarr'):
            (self.root / 'upload_cleanup' / app).mkdir(parents=True)
        for name in ('load-config.sh', 'select-service.sh'):
            shutil.copyfile(repo / 'scripts' / name, self.root / 'scripts' / name)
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

"""Offline tests for the optional service-user hook publisher."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import publish_hooks as hooks

LOOKUP_FILES = {'scripts/srrdb_lookup.py', 'radarr/radarr_release.py'}


class ManifestTests(unittest.TestCase):
    def test_installed_manifests_are_pinned_to_known_predecessors(self):
        pre_lookup = set(hooks.FILES) - LOOKUP_FILES
        pre_nfo = pre_lookup - {'scripts/nfo_repair.py'}
        for patch_number in range(6):
            old = hooks.installed_files(f'1.2.{patch_number}-0123456789abcdef')
            self.assertEqual(set(old), pre_nfo if patch_number >= 4 else pre_nfo - {'scripts/subtitle_check.py'})
        self.assertEqual(set(hooks.installed_files('1.3.0-c2e5350a4cf666a8')), pre_nfo)
        for snapshot in ('1.3.1-1d02f80f4a5f460f', '1.3.2-68ac5aa06b49299c', '1.3.3-5d078636262e306a'):
            self.assertEqual(set(hooks.installed_files(snapshot)), pre_lookup)
        for snapshot in ('1.3.4-83927998aa9c65f0', '1.3.5-910004d3621234c0', '1.3.6-32c2aa025effe9c1'):
            self.assertIn(snapshot, hooks.PREVIOUS_MANIFESTS)
            self.assertEqual(set(hooks.installed_files(snapshot)), pre_lookup | LOOKUP_FILES)
        for snapshot in ('1.3.0-0123456789abcdef', '1.3.1-c2e5350a4cf666a8',
                         '1.3.3-5d078636262e306b', '1.3.4-83927998aa9c65f1', '2.0.0-0123456789abcdef'):
            self.assertEqual(hooks.installed_files(snapshot), hooks.FILES)

    def test_runtime_allowlist_and_deterministic_names(self):
        data = hooks.contents(hooks.ROOT)
        self.assertIn('upload_cleanup/sonarr/uppollo-completions.awk', data)
        self.assertIn('radarr/uppollo_connection_test.py', data)
        self.assertIn('sonarr/uppollo_connection_test.py', data)
        self.assertIn('scripts/auto_cleanup.py', data)
        self.assertIn('scripts/subtitle_check.py', data)
        self.assertIn('scripts/nfo_repair.py', data)
        self.assertTrue(LOOKUP_FILES <= data.keys())
        for name in data:
            self.assertTrue(name == 'VERSION' or name.endswith(('.py', '.awk', '.sh')))
            self.assertNotIn(Path(name).name, {'publish_hooks.py', 'recovery_ui.py', 'setup.sh', 'cleanup.sh'})
            self.assertFalse(Path(name).name.startswith(('test', 'ui_')))
        initial = hooks.release_name(data)
        self.assertEqual(hooks.release_name(dict(reversed(data.items()))), initial)
        self.assertNotEqual(hooks.release_name({**data, 'scripts/auto_cleanup.py': b'changed'}), initial)
        for bad in (b'/etc', b'..', b'1.2.3/../', b'1.2.3\nsecret', b'v1.2.3'):
            with self.assertRaises(hooks.Skip):
                hooks.release_name({**data, 'VERSION': bad})

    def test_root_cannot_publish(self):
        with patch.object(os, 'geteuid', return_value=0, create=True), self.assertRaises(hooks.Skip):
            hooks.publish(hooks.ROOT)


@unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'Requires a non-root Linux service user')
class PublishTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.config = self.root / 'config'
        self.live = self.config / 'live'
        for folder in ('config', 'config/radarr', 'config/sonarr', *hooks.DIRS):
            (self.root / folder).mkdir(mode=0o700)
        for name in hooks.FILES:
            (self.root / name).write_bytes(b'1.3.0\n' if name == 'VERSION' else name.encode())
        for name in hooks.LINKS:
            path = self.config / name
            path.write_bytes(b'private-sentinel')
            path.chmod(0o600)
            (self.root / name).symlink_to(os.path.relpath(path, (self.root / name).parent))
        for name in ('scripts/test-extra.sh', 'scripts/publish_hooks.py', 'sonarr/ui_settings.py',
                     'radarr/uppollo.conf', 'scripts/private.py', 'config/sources.json'):
            (self.root / name).write_bytes(b'private-sentinel')

    def skipped(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(hooks.main(self.root), 1)
        self.assertIn('WARNUNG', output.getvalue())
        self.assertNotIn('private-sentinel', output.getvalue())

    def install_snapshot(self, version, *, with_subtitles=False, with_nfo=False):
        # Generate the directory name from the actual fixture files. A matching
        # digest alone must not make an invalid version/file combination valid.
        data = hooks.contents(self.root)
        data['VERSION'] = (version + '\n').encode()
        for name in LOOKUP_FILES:
            del data[name]
        if not with_nfo:
            del data['scripts/nfo_repair.py']
        if not with_subtitles:
            del data['scripts/subtitle_check.py']
        folder = self.config / 'versions' / hooks.release_name(data)
        folder.parent.mkdir(mode=0o700, exist_ok=True)
        folder.mkdir(mode=0o700)
        for subdir in hooks.DIRS:
            (folder / subdir).mkdir(mode=0o700)
        for name, body in data.items():
            (folder / name).write_bytes(body)
            (folder / name).chmod(hooks.mode(name))
        for name, target in hooks.LINKS.items():
            (folder / name).symlink_to(target)
        self.live.symlink_to(folder.relative_to(self.config))
        return folder

    def test_upgrade_all_previous_hook_versions(self):
        (self.root / 'VERSION').write_bytes(b'1.3.0\n')
        for patch_number in range(6):
            version = f'1.2.{patch_number}'
            with self.subTest(version=version):
                old = self.install_snapshot(version, with_subtitles=patch_number >= 4)
                target = hooks.publish(self.root)
                self.assertEqual(self.live.resolve(), self.config / target)
                self.assertEqual((self.live / 'VERSION').read_bytes(), b'1.3.0\n')
                self.assertTrue((self.live / 'scripts/subtitle_check.py').is_file())
                self.assertTrue((self.live / 'scripts/nfo_repair.py').is_file())
                for name in LOOKUP_FILES:
                    self.assertTrue((self.live / name).is_file())
                    self.assertFalse((old / name).exists())
                self.assertFalse((old / 'scripts/nfo_repair.py').exists())
                self.assertEqual((old / 'VERSION').read_text().strip(), version)
                self.assertEqual((old / 'scripts/subtitle_check.py').exists(), patch_number >= 4)
                self.assertEqual(hooks.publish(self.root), target)
                self.live.unlink()

    def test_manifest_cannot_be_chosen_by_adding_or_removing_a_file(self):
        for version, with_subtitles in (('1.2.3', True), ('1.2.4', False), ('1.2.5', False), ('1.3.0', True)):
            with self.subTest(version=version):
                old = self.install_snapshot(version, with_subtitles=with_subtitles)
                self.skipped()
                self.assertEqual(self.live.resolve(), old)
                self.live.unlink()

    def test_unknown_build_cannot_claim_the_pre_lookup_file_list(self):
        for version in ('1.3.3', '1.3.4', '1.3.5', '1.3.6'):
            with self.subTest(version=version):
                old = self.install_snapshot(version, with_subtitles=True, with_nfo=True)
                self.skipped()
                self.assertEqual(self.live.resolve(), old)
                self.live.unlink()

    def test_legacy_snapshot_still_requires_matching_digest_and_version(self):
        old = self.install_snapshot('1.2.3')
        for name in ('scripts/srrdb_check.py', 'VERSION'):
            with self.subTest(name=name):
                file = old / name
                original = file.read_bytes()
                file.write_bytes(b'1.2.2\n')
                self.skipped()
                self.assertEqual(self.live.resolve(), old)
                file.write_bytes(original)

    def test_snapshot_is_complete_private_and_idempotent(self):
        target = hooks.publish(self.root)
        self.assertRegex(target, r'^versions/1\.3\.0-[a-f0-9]{16}$')
        self.assertEqual(os.readlink(self.live), target)
        for directory in ('versions', target, *(target + '/' + d for d in hooks.DIRS)):
            self.assertEqual((self.config / directory).stat().st_mode & 0o777, 0o700)
        for name, body in hooks.contents(self.live.resolve(), self.config.stat().st_dev).items():
            file = self.live / name
            self.assertNotIn(b'private-sentinel', body)
            self.assertEqual(file.read_bytes(), (self.root / name).read_bytes())
            self.assertEqual(file.stat().st_mode & 0o777, 0o755 if name.endswith('.sh') else 0o644)
        for name, dest in hooks.LINKS.items():
            self.assertEqual(os.readlink(self.live / name), dest)
            self.assertTrue((self.live / name).samefile(self.config / name))
            self.assertEqual((self.config / name).read_bytes(), b'private-sentinel')
        before = self.live.lstat()
        (self.config / 'arrporter.conf').write_bytes(b'updated')
        self.assertEqual(hooks.publish(self.root), target)
        self.assertTrue(os.path.samestat(self.live.lstat(), before))
        self.assertEqual((self.live / 'arrporter.conf').read_bytes(), b'updated')

    def test_update_rollback_and_interrupted_switch(self):
        first = hooks.publish(self.root)
        old = self.live.resolve()
        (self.root / 'VERSION').write_bytes(b'1.3.1\n')
        with patch.object(os, 'replace', side_effect=OSError('private-sentinel')):
            self.skipped()
        self.assertEqual(self.live.resolve(), old)
        self.assertFalse(list(self.config.glob('.live-*')))
        second = hooks.publish(self.root)
        self.assertNotEqual(first, second)
        self.assertEqual((old / 'VERSION').read_bytes(), b'1.3.0\n')
        self.assertEqual((self.live / 'VERSION').read_bytes(), b'1.3.1\n')
        (self.root / 'VERSION').write_bytes(b'1.3.0\n')
        self.assertEqual(hooks.publish(self.root), first)
        self.assertEqual(self.live.resolve(), old)
        self.assertTrue((self.config / second).is_dir())
        (self.root / 'scripts/auto_cleanup.py').write_bytes(b'new')
        self.assertNotIn(hooks.publish(self.root), {first, second})
        self.assertEqual((old / 'scripts/auto_cleanup.py').read_bytes(), b'scripts/auto_cleanup.py')

    def test_tampering_blocks_both_upgrade_and_rollback(self):
        original = self.config / hooks.publish(self.root)
        (self.root / 'VERSION').write_bytes(b'1.3.1\n')
        current = self.config / hooks.publish(self.root)
        (original / 'radarr/radarr-import-chain.sh').write_bytes(b'modified')
        (self.root / 'VERSION').write_bytes(b'1.3.0\n')
        self.skipped()
        self.assertEqual(self.live.resolve(), current)
        self.assertEqual((original / 'radarr/radarr-import-chain.sh').read_bytes(), b'modified')
        unexpected = current / 'scripts/extra.py'
        unexpected.write_bytes(b'unexpected')
        (self.root / 'VERSION').write_bytes(b'1.4.0\n')
        self.skipped()
        self.assertEqual(self.live.resolve(), current)
        self.assertEqual(unexpected.read_bytes(), b'unexpected')
        unexpected.unlink()
        (current / 'radarr/filters.conf').unlink()
        (current / 'radarr/filters.conf').symlink_to('../../../sonarr/filters.conf')
        self.skipped()
        self.assertEqual(self.live.resolve(), current)

    def test_foreign_paths_are_untouched(self):
        self.live.write_bytes(b'private-sentinel')
        self.skipped()
        self.assertEqual(self.live.read_bytes(), b'private-sentinel')
        self.live.unlink()
        for target in ('../other', 'versions/1.2.0-abcdef0123456789', str(self.config / 'radarr')):
            self.live.symlink_to(target)
            self.skipped()
            self.assertEqual(os.readlink(self.live), target)
            self.live.unlink()
        self.assertFalse((self.config / 'versions').exists())
        (self.config / 'versions').symlink_to('radarr')
        self.skipped()
        self.assertFalse(os.path.lexists(self.live))
        self.assertEqual([p.name for p in (self.config / 'radarr').iterdir()], ['filters.conf'])

    def test_lock_unsafe_config_and_missing_secret_files(self):
        import fcntl
        lock = os.open(self.config, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.skipped()
        finally:
            os.close(lock)
        for path in (self.config, self.config / 'sonarr', *(self.config / name for name in hooks.LINKS)):
            old = path.stat().st_mode & 0o777
            path.chmod(old | 0o004)
            self.skipped()
            path.chmod(old)
        for name in hooks.LINKS:
            file = self.config / name
            renamed = file.rename(file.with_suffix('.orig'))
            self.skipped()
            file.symlink_to(renamed)
            self.skipped()
            file.unlink()
            os.link(renamed, file)
            self.skipped()
            file.unlink()
            renamed.rename(file)
        self.assertFalse(os.path.lexists(self.live))
        self.assertFalse((self.config / 'versions').exists())

    def test_incomplete_or_redirected_bundle_does_not_replace_live(self):
        original = hooks.publish(self.root)
        module = self.root / 'scripts/auto_cleanup.py'
        module.unlink()
        self.skipped()
        module.symlink_to(self.config / 'arrporter.conf')
        self.skipped()
        self.assertEqual(os.readlink(self.live), original)
        self.assertEqual((self.live / 'scripts/auto_cleanup.py').read_bytes(), b'scripts/auto_cleanup.py')


if __name__ == '__main__':
    unittest.main()

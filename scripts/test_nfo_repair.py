"""Exercise NFO replacement with real files, including indirection and rollback."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nfo_repair import repair_nfos


OLD = b'Info\r\n'
ORIGINAL = b'Info\n'
DIGEST = hashlib.sha256(OLD).hexdigest()


class RepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.download, self.library = self.root / 'download', self.root / 'library'
        self.download.mkdir()
        self.library.mkdir()
        self.snapshot = self.root / 'backup.extra'
        self.snapshot.write_bytes(ORIGINAL)
        self.target = self.download / 'movie.nfo'
        self.duplicate = self.download / 'movie(1).nfo'
        self.others = [self.target, self.duplicate]
        self.local = {path: DIGEST for path in self.others}
        self.sidecars = {self.library / path.name: DIGEST for path in self.others}
        for path in self.others:
            path.write_bytes(OLD)
        self.originals = {path: path.stat() for path in self.others}

    def download_repair(self, data=ORIGINAL, **opts):
        return repair_nfos(self.download, self.local, self.target, data, source=True, **opts)

    def verify_unchanged(self):
        self.assertEqual(set(self.download.iterdir()), set(self.local))
        for path, before in self.originals.items():
            self.assertTrue(os.path.samestat(path.stat(), before))
            self.assertEqual(path.read_bytes(), OLD)

    def test_existing_match_keeps_download_inode(self):
        with self.download_repair(OLD):
            self.assertFalse(self.duplicate.exists())
        self.assertTrue(os.path.samestat(self.target.stat(), self.originals[self.target]))
        self.assertEqual(list(self.download.iterdir()), [self.target])

    def test_numbered_match_supplies_canonical_name_and_keeps_old_hardlinks_intact(self):
        self.duplicate.write_bytes(ORIGINAL)
        self.local[self.duplicate] = hashlib.sha256(ORIGINAL).hexdigest()
        previous = self.root / 'previous.nfo'
        os.link(self.target, previous)
        with self.download_repair():
            self.assertFalse(self.duplicate.exists())
            self.assertTrue(os.path.samestat(self.target.stat(), self.originals[self.duplicate]))
        self.assertEqual(self.target.read_bytes(), ORIGINAL)
        self.assertEqual(previous.read_bytes(), OLD)
        self.assertEqual(list(self.download.iterdir()), [self.target])

    def test_numbered_match_restores_each_original_when_staging_fails(self):
        self.duplicate.write_bytes(ORIGINAL)
        self.local[self.duplicate] = hashlib.sha256(ORIGINAL).hexdigest()
        with self.assertRaisesRegex(OSError, 'failure'), self.download_repair():
            self.assertEqual(self.target.read_bytes(), ORIGINAL)
            raise OSError('failure')
        self.assertEqual(self.target.read_bytes(), OLD)
        self.assertEqual(self.duplicate.read_bytes(), ORIGINAL)
        self.assertEqual(set(self.download.iterdir()), set(self.local))
        for path, before in self.originals.items():
            self.assertTrue(os.path.samestat(path.stat(), before))

    def test_download_is_independent_and_existing_links_survive(self):
        seeding = self.root / 'seed.nfo'
        os.link(self.target, seeding)
        for path in self.others:
            os.link(path, self.library / path.name)
        unrelated = self.library / 'other.nfo'
        unrelated.write_bytes(b'other')
        canonical = self.library / self.target.name
        with self.download_repair(), repair_nfos(self.library, self.sidecars, canonical, ORIGINAL, link=self.snapshot):
            self.assertTrue(canonical.samefile(self.snapshot))
            self.assertFalse(canonical.samefile(self.target))
            self.assertFalse((self.library / self.duplicate.name).exists())
        self.assertEqual(self.target.read_bytes(), ORIGINAL)
        self.assertEqual(seeding.read_bytes(), OLD)
        self.assertEqual(unrelated.read_bytes(), b'other')
        self.assertEqual(set(self.library.iterdir()), {canonical, unrelated})

    def test_no_writes_when_dry_or_download_disappeared(self):
        with self.download_repair(dry_run=True), repair_nfos(
                self.library, self.sidecars, self.library / 'canonical.nfo', ORIGINAL,
                link=self.root / 'future.extra', dry_run=True):
            self.verify_unchanged()
            self.assertFalse(list(self.library.iterdir()))
        self.download.rename(self.root / 'gone')
        with self.download_repair():
            self.assertFalse(self.download.exists())

    def test_repair_can_publish_under_a_new_name(self):
        new = self.download / 'correct.nfo'
        with repair_nfos(self.download, self.local, new, ORIGINAL, source=True):
            self.assertEqual(new.read_bytes(), ORIGINAL)
        self.assertEqual(list(self.download.iterdir()), [new])

    def test_rollback_restores_both_sets_after_failure_staging_transit(self):
        for path in self.sidecars:
            path.write_bytes(OLD)
        for target in (self.library / self.target.name, self.library / 'canonical.nfo'):
            with self.subTest(target=target), self.assertRaisesRegex(OSError, 'failure'):
                with self.download_repair(), repair_nfos(self.library, self.sidecars, target, ORIGINAL, link=self.snapshot):
                    self.assertTrue(target.samefile(self.snapshot))
                    raise OSError('failure')
            self.verify_unchanged()
            self.assertEqual(set(self.library.iterdir()), set(self.sidecars))
            self.assertTrue(all(path.read_bytes() == OLD for path in self.sidecars))

    def test_invalid_source_or_library_conflict_prevents_overwrite(self):
        foreign = self.library / 'canonical.nfo'
        foreign.write_bytes(b'foreign')
        with self.assertRaises(ValueError):
            with self.download_repair(), repair_nfos(self.library, self.sidecars, foreign, ORIGINAL):
                self.fail('unexpected overwrite')
        self.verify_unchanged()
        self.assertEqual(foreign.read_bytes(), b'foreign')
        self.duplicate.write_bytes(b'new download')
        with self.assertRaises(ValueError), self.download_repair():
            self.fail('changed file accepted')
        self.duplicate.unlink()
        with self.assertRaises(ValueError), self.download_repair():
            self.fail('incomplete set accepted')
        self.assertEqual(self.target.read_bytes(), OLD)

    def test_failure_retiring_duplicate_restores_canonical(self):
        unlink = Path.unlink
        def fail(path, **kw):
            if path == self.duplicate:
                raise PermissionError
            return unlink(path, **kw)
        with patch.object(Path, 'unlink', fail), self.assertRaises(PermissionError), self.download_repair():
            self.fail('failed unlink ignored')
        self.verify_unchanged()

    def test_unrelated_or_unsafe_names(self):
        for target in (self.root / 'foreign.nfo', self.download / 'film.mkv',
                       self.download / '.hidden.nfo', self.download / 'Subs' / 'film.nfo'):
            with self.subTest(target=target), self.assertRaises(ValueError), repair_nfos(
                    self.download, self.local, target, ORIGINAL, source=True):
                self.fail('unsafe target accepted')
        self.verify_unchanged()

    @unittest.skipUnless(os.name == 'posix', 'Linux symlink semantics')
    def test_no_follow_symlink(self):
        self.duplicate.unlink()
        self.duplicate.symlink_to(self.target)
        with self.assertRaises(ValueError), self.download_repair():
            self.fail('symlink followed')
        self.assertTrue(self.duplicate.is_symlink())
        self.assertEqual(self.target.read_bytes(), OLD)

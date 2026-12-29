"""Extras-only callbacks must reach neither the upload pipeline nor the network."""
from argparse import Namespace
import contextlib
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch, Mock

import sonarr_uppollo as s


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.base = root / 'transit'
        self.series = root / 'Series'
        self.dest = self.series / 'Season 01'
        self.src = root / 'complete' / 'Series.S01-G'
        self.video = self.dest / 'Renamed episode.mkv'
        self.dest.mkdir(parents=True)
        self.video.write_bytes(b'video')
        self.src.mkdir(parents=True)
        self.config = dict(SONARR_EXTRAS_ONLY='true', DRY_RUN='false',
                           AUTO_CLEANUP='true', TRANSIT_BASE=str(self.base))
        self.args = Namespace(check=False, dry_run=False)
        self.event = dict(sonarr_series_id='100', sonarr_download_id='job',
                          sonarr_eventtype='Download', sonarr_series_path=str(self.series),
                          sonarr_sourcepath=str(self.src), sonarr_sourcefolder=str(self.src.parent),
                          sonarr_episodefile_paths=str(self.video))
        forbidden = Mock(side_effect=AssertionError('unexpected network or upload action'))
        self.addCleanup(forbidden.assert_not_called)
        for mock in (patch.object(s, 'LOG_PATH', None),
                     patch.object(s, 'lock', lambda p: contextlib.nullcontext()),
                     patch.object(s, 'http_json', forbidden), patch.object(s, 'check_srrdb', forbidden),
                     patch.object(s, 'check_xrel', forbidden), patch.object(s, 'check_indexer', forbidden),
                     patch.object(s, 'payload_for', forbidden), patch('uppollo_connection_test.check_connection', forbidden),
                     patch.dict('sys.modules', auto_cleanup=Mock(start=forbidden))):
            mock.start()
            self.addCleanup(mock.stop)

    def invoke(self, **changes):
        s.run(self.config, dict(self.event, **changes), self.args)

    def test_test_and_invalid_mode_never_contact_uppollo(self):
        self.invoke(sonarr_eventtype='Test')
        self.args.check = True
        self.invoke()
        self.assertFalse(self.base.exists())
        self.config['SONARR_EXTRAS_ONLY'] = 'yes'
        with self.assertRaisesRegex(ValueError, 'SONARR_EXTRAS_ONLY'):
            self.invoke()

    def test_copy_only_current_extras_and_repeat(self):
        (self.src.parent / 'other.nfo').write_bytes(b'unrelated')
        (self.dest / 'older.nfo').write_bytes(b'other episode')
        (self.src / 'original.NFO').write_bytes(b'release')
        (self.src / 'Subs').mkdir()
        for ext in ('srt', 'sub', 'IDX', 'vtt', 'ass', 'ssa', 'sup', 'IFO'):
            (self.src / 'Subs' / ('original.de.' + ext)).write_bytes(b'sub')
        for name in ('original.mkv', 'test.sfv', 'test.rar'):
            (self.src / name).write_bytes(b'excluded')
        (self.src / 'Sample').mkdir()
        (self.src / 'Sample' / 'sample.nfo').write_bytes(b'sample')
        self.invoke()
        self.invoke()
        self.assertEqual({p.name for p in self.dest.iterdir()},
                         {self.video.name, 'older.nfo', 'original.NFO', 'Subs'})
        self.assertEqual((self.dest / 'older.nfo').read_bytes(), b'other episode')
        self.assertEqual(self.video.read_bytes(), b'video')
        self.assertEqual((self.dest / 'original.NFO').read_bytes(), b'release')
        self.assertFalse((self.dest / 'original.NFO').samefile(self.src / 'original.NFO'))
        self.assertEqual(len(list((self.dest / 'Subs').iterdir())), 8)
        self.assertEqual((self.dest / 'Subs/original.de.IFO').read_bytes(), b'sub')
        self.assertEqual({p.name for p in self.base.iterdir()}, {'_state', '_events', '_logs'})
        self.assertFalse(list((self.base / '_state').glob('*.json')))

    def test_nested_pack_uses_early_snapshot_after_download_removal(self):
        episode = self.src / 'Episode01'
        episode.mkdir()
        (episode / 'original.srt').write_bytes(b'episode')
        (self.src / 'release.nfo').write_bytes(b'pack')
        second = self.dest / 'second.mkv'
        second.write_bytes(b'video')
        self.invoke(sonarr_eventtype='Grab', sonarr_release_title=self.src.name)
        self.invoke(sonarr_episodefile_paths='', sonarr_episodefile_sourcefolder=str(episode),
                    sonarr_episodefile_sourcepath=str(episode / 'video.mkv'))
        self.assertFalse((self.dest / 'release.nfo').exists())
        shutil.rmtree(self.src)
        self.invoke(sonarr_episodefile_paths=f'{self.video}|{second}', sonarr_episodefile_count='2')
        self.assertEqual((self.dest / 'release.nfo').read_bytes(), b'pack')
        self.assertEqual((self.dest / 'Episode01' / 'original.srt').read_bytes(), b'episode')

    def test_single_file_does_not_import_other_downloads(self):
        for name in ('one.mkv', 'one.de.srt', 'one.nfo', 'one.ifo', 'one.de.sup',
                     'oneTwo.nfo', 'other.idx', 'other.ifo', 'two.sup'):
            (self.src / name).write_bytes(b'data')
        self.invoke(sonarr_sourcepath=str(self.src / 'one.mkv'))
        self.assertEqual({p.name for p in self.dest.iterdir()},
                         {self.video.name, 'one.de.srt', 'one.nfo', 'one.ifo', 'one.de.sup'})

    def test_emptied_source_keeps_early_capture(self):
        extra = self.src / 'pack.nfo'
        extra.write_bytes(b'original')
        self.invoke(sonarr_episodefile_paths='', sonarr_episodefile_sourcepath=str(self.src / 'short.mkv'),
                    sonarr_release_title=self.src.name.lower())
        extra.unlink()
        self.invoke()
        self.assertEqual((self.dest / 'pack.nfo').read_bytes(), b'original')

    def test_unknown_folder_uses_only_scoped_early_capture(self):
        (self.src / 'short.de.srt').write_bytes(b'original')
        (self.src / 'unrelated.nfo').write_bytes(b'unrelated')
        self.invoke(sonarr_episodefile_paths='', sonarr_episodefile_sourcepath=str(self.src / 'short.mkv'))
        shutil.rmtree(self.src)
        self.invoke()
        self.assertEqual((self.dest / 'short.de.srt').read_bytes(), b'original')
        self.assertFalse((self.dest / 'unrelated.nfo').exists())

    def test_blackhole_pack_without_grab(self):
        self.config['BLACKHOLE_BASE'] = str(self.src.parent)
        folder = self.src / 'S01E01'
        folder.mkdir()
        (self.src / 'pack.nfo').write_bytes(b'original')
        self.invoke(sonarr_episodefile_paths='', sonarr_download_client_type='Usenet Blackhole',
                    sonarr_episodefile_sourcepath=str(folder / 'one.mkv'))
        shutil.rmtree(self.src)
        self.invoke(sonarr_download_client_type='Usenet Blackhole')
        self.assertEqual((self.dest / 'pack.nfo').read_bytes(), b'original')

    def test_dry_runs_and_live_replay(self):
        (self.src / 'release.nfo').write_bytes(b'original')
        self.config['DRY_RUN'] = 'true'
        self.invoke()
        self.assertFalse((self.dest / 'release.nfo').exists())
        self.config['DRY_RUN'] = 'false'
        self.args.dry_run = True
        self.invoke()
        self.assertFalse((self.dest / 'release.nfo').exists())
        self.args.dry_run = False
        shutil.rmtree(self.src)
        self.invoke()
        self.assertEqual((self.dest / 'release.nfo').read_bytes(), b'original')

    def test_conflict_blocks_whole_batch(self):
        (self.src / 'one.srt').write_bytes(b'sub')
        (self.src / 'two.nfo').write_bytes(b'new')
        (self.dest / 'two.nfo').write_bytes(b'old')
        with self.assertRaisesRegex(ValueError, 'Namenskonflikt'):
            self.invoke()
        self.assertEqual((self.dest / 'two.nfo').read_bytes(), b'old')
        self.assertFalse((self.dest / 'one.srt').exists())

    def test_bad_snapshot_and_missing_source(self):
        (self.src / 'one.srt').write_bytes(b'sub')
        self.args.dry_run = True
        self.invoke()
        self.args.dry_run = False
        shutil.rmtree(self.src)
        next(self.base.rglob('*.extra')).write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'Sicherung'):
            self.invoke()
        with self.assertRaisesRegex(ValueError, 'Sicherung'):
            self.invoke(sonarr_download_id='different')
        self.assertFalse((self.dest / 'one.srt').exists())

    def test_multiple_seasons_and_outside_series_rejected(self):
        (self.src / 'one.srt').write_bytes(b'sub')
        second = self.series / 'Season 02' / 'video.mkv'
        second.parent.mkdir()
        second.write_bytes(b'episode')
        with self.assertRaisesRegex(ValueError, 'Mehrere Zielordner'):
            self.invoke(sonarr_episodefile_paths=f'{self.video}|{second}')
        with self.assertRaisesRegex(ValueError, 'außerhalb'):
            self.invoke(sonarr_episodefile_paths=str(self.src / 'one.srt'))
        self.assertFalse((self.dest / 'one.srt').exists())

    def test_destination_symlink_rejected(self):
        (self.src / 'Subs').mkdir()
        (self.src / 'Subs' / 'one.srt').write_bytes(b'sub')
        try:
            (self.dest / 'Subs').symlink_to(self.series, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse((self.series / 'one.srt').exists())

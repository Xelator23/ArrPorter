from argparse import Namespace
import contextlib
import json
import os
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sonarr_uppollo as s

class PackCaptureTests(unittest.TestCase):
    def test_nested_pack_and_removed_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'Pack'
            episode = root / 'Episode01'
            episode.mkdir(parents=True)
            (root / 'pack.nfo').write_text('original')
            (episode / 'subtitle.srt').write_text('subtitle')
            spool = Path(temp) / 'spool'
            spool.mkdir()
            event = {'sonarr_download_id':'job', 'sonarr_series_id':'100',
                     'sonarr_episodefile_sourcefolder': str(episode)}
            grab = dict(event, sonarr_release_releasetype='SeasonPack', sonarr_release_title='Pack')
            row = {'downloadId':'job','seriesId':100,'outputPath':str(root)}
            config = {'SONARR_URL':'mock','SONARR_API_KEY':'test'}
            with patch.object(s, 'http_json', return_value={'records':[row,row], 'totalRecords':2}):
                self.assertEqual(s.pack_capture_root(config,event,grab),root)
            self.assertTrue(s.capture_extras(root,spool))
            shutil.rmtree(root)
            self.assertTrue(s.capture_available(root,spool))
            names = {Path(json.loads(p.read_text())['original']).relative_to(root).as_posix()
                     for p in spool.glob('*.json')}
            self.assertEqual(names, {'pack.nfo','Episode01/subtitle.srt'})
            for bad in [dict(row,downloadId='other'),dict(row,seriesId=999)]:
                with patch.object(s,'http_json',return_value={'records':[bad],'totalRecords':1}):
                    self.assertIsNone(s.pack_capture_root(config,event,grab))
            for bad in [dict(row,outputPath=temp),dict(row,outputPath=str(Path(temp)/'Other'))]:
                with patch.object(s,'http_json',return_value={'records':[bad],'totalRecords':1}):
                    with self.assertRaises(ValueError):
                        s.pack_capture_root(config,event,grab)
            with patch.object(s,'http_json',return_value={'records':[row,dict(row,outputPath=temp)],'totalRecords':2}):
                with self.assertRaises(ValueError):
                    s.pack_capture_root(config,event,grab)


class BlackholeCaptureTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / 'inbox' / 'Example.2024.S01.1080p-G'
        self.folder = self.root / 'Example.2024.S01E03.1080p-G'
        self.folder.mkdir(parents=True)
        self.series = base / 'library' / 'Example (2025)'
        self.series.mkdir(parents=True)
        self.transit = base / 'transit'
        self.config = dict(SONARR_URL='mock', SONARR_API_KEY='test', UPPOLLO_URL='mock', API_KEY='test',
                           TRANSIT_BASE=str(self.transit), BLACKHOLE_BASE=str(self.root.parent))
        self.event = dict(sonarr_eventtype='Download', sonarr_series_id='100', sonarr_download_id='job',
                          sonarr_download_client_type='Usenet Blackhole', sonarr_series_path=str(self.series),
                          sonarr_episodefile_sourcepath=str(self.folder / 'example.mkv'),
                          sonarr_episodefile_sourcefolder=str(self.folder),
                          sonarr_episodefile_seasonnumber='1', sonarr_episodefile_episodenumbers='3')
        self.queue = self.enterContext(patch.object(s, 'http_json', return_value={'records': [], 'totalRecords': 0}))
        self.enterContext(patch.object(s, 'LOG_PATH', None))
        self.enterContext(patch.object(s, 'log'))
        if os.name == 'nt':
            self.enterContext(patch.object(s, 'lock', lambda path: contextlib.nullcontext()))

    def test_first_manual_callback_secures_pack_before_episode_removal(self):
        other = self.root / 'Example.2024.S01E01.1080p-G'
        other.mkdir()
        (other / 'episode.nfo').write_text('episode')
        (self.root / 'pack.srt').write_text('sub')
        (self.root.parent / 'unrelated.nfo').write_text('foreign')
        s.run(self.config, self.event, Namespace(check=False, dry_run=False))
        spool, = (self.transit / '_events').glob('*/extras')
        self.queue.assert_called_once()
        self.assertIn('/queue?', self.queue.call_args.args[0])
        shutil.rmtree(self.root)
        self.assertTrue(s.capture_available(self.folder, spool))
        saved = s.capture_records(self.root, spool)
        self.assertEqual({p.name for p, _, _ in saved}, {'episode.nfo', 'pack.srt'})
        self.assertEqual(len(list(spool.glob('*.json'))), 2)

    def test_missing_first_source_cannot_be_completed_from_a_later_download(self):
        self.folder.rmdir()
        args = Namespace(check=False, dry_run=False)
        s.run(self.config, self.event, args)
        self.folder.mkdir()
        (self.root / 'later.nfo').write_text('unrelated')
        s.run(self.config, self.event, args)
        spool, = (self.transit / '_events').glob('*/extras')
        self.assertFalse(s.capture_available(self.root, spool))
        self.assertFalse(list(spool.glob('*.json')))

    def test_replay_does_not_infer_a_new_main_folder(self):
        s.run(self.config, self.event, Namespace(check=False, dry_run=False, replay='saved'))
        spool, = (self.transit / '_events').glob('*/extras')
        self.assertFalse(s.capture_available(self.root, spool))

    def test_ambiguous_folders_or_mismatched_imports_do_not_expand_scope(self):
        def find(**changes):
            return s.pack_capture_root(self.config, dict(self.event, **changes), None, first_live=True)
        self.assertEqual(find(), self.root)
        for changes in (dict(sonarr_episodefile_episodenumbers='1'),
                        dict(sonarr_episodefile_sourcefolder=str(self.root.parent)),
                        dict(sonarr_release_releasetype='SingleEpisode'),
                        dict(sonarr_release_title='Different.S01.1080p-G')):
            self.assertIsNone(find(**changes))
        for parent, child in (('Example.S01', 'Example.S01E03'),
                              ('Example.S01.1080p-G', 'Other.S01E03.1080p-G')):
            other = self.root.parent / parent / child
            other.mkdir(parents=True)
            self.assertIsNone(find(sonarr_episodefile_sourcefolder=str(other),
                                   sonarr_episodefile_sourcepath=str(other / 'example.mkv')))
        with self.assertRaises(ValueError):
            find(sonarr_episodefile_seasonnumber='2')
        with self.assertRaises(ValueError):
            find(sonarr_series_path=str(self.root.parent))
        (self.root / 'Foreign.S01E04.1080p-G').mkdir()
        with self.assertRaises(ValueError):
            find()

    def test_conflicting_queue_does_not_trigger_fallback(self):
        unknown = dict(downloadId='job', outputPath=str(self.root))
        self.queue.return_value = {'records': [unknown], 'totalRecords': 1}
        self.assertEqual(s.pack_capture_root(self.config, self.event, None, first_live=True), self.root)
        unknown['outputPath'] = str(self.root.parent)
        self.assertIsNone(s.pack_capture_root(self.config, self.event, None, first_live=True))
        row = dict(downloadId='job', seriesId=101, outputPath=str(self.root))
        self.queue.return_value = {'records': [row], 'totalRecords': 1}
        self.assertIsNone(s.pack_capture_root(self.config, self.event, None, first_live=True))
        for conflict in (dict(row, downloadId='other'),
                         dict(row, seriesId=100, outputPath=str(self.root.parent))):
            self.queue.return_value = {'records': [conflict], 'totalRecords': 1}
            with self.assertRaises(ValueError):
                s.pack_capture_root(self.config, self.event, None, first_live=True)

if __name__ == '__main__':
    unittest.main()

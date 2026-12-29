"""Exercise xREL planning through the hook without any external HTTP requests."""
import contextlib
import copy
import io
import json
from argparse import Namespace
from pathlib import Path
import tempfile
import unittest
import zlib
from unittest.mock import patch
from urllib.error import HTTPError

import sonarr_uppollo as s
import srrdb_check
import uppollo_connection_test
import xrel_check


class XrelPipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.library = self.root / 'library'
        self.library.mkdir()
        self.video = self.library / 'Renamed by Sonarr.mkv'
        self.video.write_bytes(b'original video bytes')
        self.upload = self.root / 'upload'
        self.upload.mkdir()
        self.base = self.root / 'transit'
        self.config = dict(SONARR_URL='mock', SONARR_API_KEY='test', UPPOLLO_URL='mock', API_KEY='test',
                           TRANSIT_BASE=str(self.base), DRY_RUN='false', FILTERS_JSON='[]',
                           CLIENT_UPLOAD_BASE=str(self.upload))
        self.event = dict(sonarr_eventtype='Download', sonarr_download_id='test-download', sonarr_series_id='1',
                          sonarr_series_path=str(self.library), sonarr_episodefile_paths=str(self.video),
                          sonarr_series_tmdbid='61178')
        self.original_name = 'series.s01e01-weebpinn.mkv'
        self.corrected_name = 'Series.S01E01-WeebPinn.mkv'
        self.plan = dict(root=str(self.root / 'download'), transitFolder='Original Folder',
                         release='Series.S01E01-WEEBPINN', releaseType='SingleEpisode',
                         videos=[dict(imported=str(self.video), relative=self.original_name)])
        self.args = Namespace(check=False, dry_run=False, no_extras_confirmed=True)
        for mock in (patch.object(s, 'LOG_PATH', None),
                     patch.object(s, 'lock', lambda p: contextlib.nullcontext()),
                     patch.object(s, 'history', return_value=[]),
                     patch.object(s, 'make_plan', side_effect=lambda *args: copy.deepcopy(self.plan)),
                     patch.object(s, 'check_indexer'), patch.object(s, 'filter_plan')):
            mock.start()
            self.addCleanup(mock.stop)

    def test_case_corrected_before_srrdb_dry_run_and_direct_file_post(self):
        def verify(release, folder, files, **kwargs):
            self.assertEqual(files, {self.corrected_name: str(self.video)})
            self.assertEqual(folder, 'Original Folder')
            return 'srrDB OK', {}
        with patch.object(xrel_check, 'fetch', return_value=b'{"dirname":"Series.S01E01-WeebPinn"}') as fetch, \
             patch.object(s, 'check_srrdb', side_effect=verify) as check, \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            self.args.dry_run = True
            s.run(self.config, self.event, self.args)
            post.assert_not_called()
            fetch.assert_called_once()
            self.assertFalse((self.base / self.corrected_name).exists())
            self.assertFalse(list((self.base / '_state').glob('*.json')))
            planned = json.loads(next((self.base / '_events').glob('*/plan.json')).read_text())
            self.assertEqual(planned['videos'][0]['relative'], self.corrected_name)
            self.assertEqual(planned['transitName'], self.corrected_name)
            self.args.dry_run = False
            s.run(self.config, self.event, self.args)
            self.assertEqual(check.call_count, 2)
            post.assert_called_once()
            self.assertEqual(post.call_args.args[1]['Path'], str(self.base / self.corrected_name))
        self.assertTrue((self.base / self.corrected_name).samefile(self.video))
        self.assertEqual(self.video.read_bytes(), b'original video bytes')
        self.assertFalse((self.library / self.corrected_name).exists())
        state = json.loads(next((self.base / '_state').glob('*.json')).read_text())
        self.assertEqual(state['path'], str(self.base / self.corrected_name))
        self.assertEqual(state['transitName'], self.corrected_name)

    def test_srrdb_lowercase_mkv_wins_for_direct_file(self):
        details = {'name': self.plan['release'], 'files': [], 'archived-files': [
            {'name': self.original_name, 'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        with patch.object(xrel_check, 'fetch', return_value=b'{"dirname":"Series.S01E01-WeebPinn"}'), \
             patch.object(srrdb_check, 'fetch', return_value=json.dumps(details).encode()) as lookup, \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            s.run(self.config, self.event, self.args)
        lookup.assert_called_once()
        dest = self.base / self.original_name
        self.assertTrue(dest.samefile(self.video))
        self.assertEqual(post.call_args.args[1]['Path'], str(dest))
        planned = json.loads(next((self.base / '_events').glob('*/plan.json')).read_text())
        self.assertEqual(planned['videos'][0]['relative'], self.original_name)
        state = json.loads(next((self.base / '_state').glob('*.json')).read_text())
        self.assertEqual(state['transitName'], self.original_name)
        self.assertIn('Vorrang vor xREL', s.LOG_PATH.read_text(encoding='utf-8'))

    def test_srrdb_crc_names_reach_plan_and_links_without_renaming_sources(self):
        release = self.plan['release']
        self.plan['transitFolder'] = release
        root = Path(self.plan['root'])
        (root / 'Subs').mkdir(parents=True)
        extras = {'episode.nfo': ('grp-101.nfo', b'release notes'),
                  'episode.de.srt': ('grp-101.srt', b'German subtitles'),
                  'Subs/episode.ifo': ('Subs/grp-101.ifo', b'DVD information'),
                  'Subs/episode.sup': ('Subs/grp-101.sup', b'PGS subtitles')}
        details = {'name': release, 'files': [], 'archived-files': [
            {'name': 'grp-101.mkv', 'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        for original, (target, data) in extras.items():
            (root / original).write_bytes(data)
            details['files'].append({'name': target, 'crc': f'{zlib.crc32(data):08X}'})
        dest = self.base / release
        with patch.object(xrel_check, 'fetch', return_value=b'{"dirname":"Series.S01E01-WeebPinn"}'), \
             patch.object(srrdb_check, 'fetch', return_value=json.dumps(details).encode()) as lookup, \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            s.run(self.config, self.event, self.args)
        lookup.assert_called_once()
        post.assert_called_once()
        self.assertEqual(post.call_args.args[1]['Path'], str(dest))
        planned = json.loads(next((self.base / '_events').glob('*/plan.json')).read_text())
        self.assertEqual((planned['transitKind'], planned['transitName']), ('directory', release))
        self.assertEqual(planned['videos'], [dict(imported=str(self.video), relative='grp-101.mkv')])
        expected = {'grp-101.mkv'} | {target for target, _ in extras.values()}
        self.assertEqual({p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file()}, expected)
        self.assertTrue((dest / 'grp-101.mkv').samefile(self.video))
        self.assertEqual(self.video.read_bytes(), b'original video bytes')
        self.assertEqual(list(self.library.iterdir()), [self.video])
        by_source = {item['original']: item for item in planned['extras']}
        self.assertEqual({p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}, set(extras))
        for original, (target, data) in extras.items():
            item = by_source[str(root / original)]
            self.assertEqual(item['relative'], target)
            self.assertTrue((dest / target).samefile(item['snapshot']))
            self.assertEqual((dest / target).read_bytes(), data)
            self.assertEqual((root / original).read_bytes(), data)

    def test_loose_episode_ignores_other_cached_ifo_and_sup(self):
        root = Path(self.plan['root'])
        (root / 'Other').mkdir(parents=True)
        for name in ('episode.IFO', 'episode.de.sup', 'other.ifo', 'Other/episode.sup'):
            (root / name).write_bytes(b'data')
        spool = self.base / 'saved'
        spool.mkdir(parents=True)
        s.capture_extras(root, spool)
        extras = s.extras_for(self.plan, spool, '', single_video=root / 'episode.mkv')
        self.assertEqual({item['relative'] for item in extras}, {'episode.IFO', 'episode.de.sup'})

    def test_srrdb_crc_in_different_directory_stops_before_plan_and_post(self):
        release = self.plan['release']
        self.plan['transitFolder'] = release
        root = Path(self.plan['root'])
        root.mkdir()
        subtitle = root / 'episode.srt'
        subtitle.write_bytes(b'subtitles')
        details = {'name': release, 'files': [
            {'name': 'Subs/grp-101.srt', 'crc': f'{zlib.crc32(subtitle.read_bytes()):08X}'}],
            'archived-files': [{'name': self.original_name, 'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        self.config['XREL_CHECK'] = 'false'
        with patch.object(srrdb_check, 'fetch', return_value=json.dumps(details).encode()), \
             patch.object(s, 'http_json') as post:
            with self.assertRaisesRegex(ValueError, 'srrDB:'):
                s.run(self.config, self.event, self.args)
            post.assert_not_called()
        self.assertFalse((self.base / release).exists())
        self.assertFalse(list((self.base / '_events').glob('*/plan.json')))
        self.assertFalse(list((self.base / '_state').glob('*.json')))
        self.assertEqual(subtitle.read_bytes(), b'subtitles')

    def test_403_switch_logged_before_srrdb_dry_run(self):
        denied = HTTPError('https://api.xrel.to/', 403, 'Forbidden', {}, io.BytesIO())
        self.args.dry_run = True
        with patch.object(xrel_check, 'fetch', side_effect=[denied, b'{"dirname":"Series.S01E01-WeebPinn"}']) as fetch, \
             patch.object(s, 'check_srrdb', return_value=('srrDB OK', {})) as check, \
             patch.object(s, 'http_json') as post:
            s.run(self.config, self.event, self.args)
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(fetch.call_args.args[0].startswith(xrel_check.ALTERNATE_API_BASE + '/p2p/'))
        self.assertEqual(check.call_args.args[2], {self.corrected_name: str(self.video)})
        log = s.LOG_PATH.read_text(encoding='utf-8')
        self.assertIn('api-alternate.xrel.top', log)
        self.assertLess(log.index('HTTP 403'), log.index('srrDB OK'))
        post.assert_not_called()

    def test_different_release_stops_before_srrdb_or_post(self):
        with patch.object(xrel_check, 'fetch', return_value=b'{"dirname":"Other.Series.S01E01-WeebPinn"}'), \
             patch.object(s, 'check_srrdb') as check, patch.object(s, 'http_json') as post:
            for dry in (True, False):
                self.args.dry_run = dry
                with self.assertRaisesRegex(ValueError, 'xREL: Release-Name weicht ab'):
                    s.run(self.config, self.event, self.args)
            check.assert_not_called()
            post.assert_not_called()
        self.assertFalse((self.base / self.corrected_name).exists())
        self.assertFalse(list((self.base / '_state').glob('*.json')))
        self.assertEqual(self.video.read_bytes(), b'original video bytes')

    def test_directory_keeps_original_folder_and_imported_video(self):
        self.plan['release'] = 'Series.S01E01-GROUP'
        self.plan['videos'][0]['relative'] = 'series.s01e01-group.mkv'
        corrected = 'Series.S01E01-Group.mkv'
        self.args.dry_run = True
        def verify(release, folder, files, **kwargs):
            self.assertEqual(files, {corrected: str(self.video)})
            return 'srrDB OK', {}
        with patch.object(xrel_check, 'fetch', return_value=b'{"dirname":"Series.S01E01-Group"}'), \
             patch.object(s, 'check_srrdb', side_effect=verify), patch.object(s, 'http_json') as post:
            s.run(self.config, self.event, self.args)
            post.assert_not_called()
        planned = json.loads(next((self.base / '_events').glob('*/plan.json')).read_text())
        self.assertEqual(planned['transitKind'], 'directory')
        self.assertEqual(planned['transitFolder'], 'Original Folder')
        self.assertEqual(planned['videos'], [dict(imported=str(self.video), relative=corrected)])
        self.assertFalse((self.base / 'Original Folder').exists())
        self.assertEqual(self.video.read_bytes(), b'original video bytes')

    def test_test_event_validates_config_without_xrel_lookup(self):
        with patch.object(uppollo_connection_test, 'check_connection', return_value='Connection OK') as connection, \
             patch.object(s, 'check_xrel') as check:
            s.run(self.config, {'sonarr_eventtype': 'Test'}, self.args)
            connection.assert_called_once()
            check.assert_not_called()
            connection.reset_mock()
            self.config['XREL_CHECK'] = 'yes'
            with self.assertRaisesRegex(ValueError, 'XREL_CHECK muss true oder false sein'):
                s.run(self.config, {'sonarr_eventtype': 'Test'}, self.args)
            connection.assert_not_called()
            check.assert_not_called()


if __name__ == '__main__':
    unittest.main()

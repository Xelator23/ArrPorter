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
        self.series = self.root / 'library'
        self.library = self.series / 'Season 01'
        self.library.mkdir(parents=True)
        self.video = self.library / 'Renamed by Sonarr.mkv'
        self.video.write_bytes(b'original video bytes')
        self.upload = self.root / 'upload'
        self.upload.mkdir()
        self.base = self.root / 'transit'
        self.config = dict(SONARR_URL='mock', SONARR_API_KEY='test', UPPOLLO_URL='mock', API_KEY='test',
                           TRANSIT_BASE=str(self.base), DRY_RUN='false', FILTERS_JSON='[]',
                           CLIENT_UPLOAD_BASE=str(self.upload))
        self.event = dict(sonarr_eventtype='Download', sonarr_download_id='test-download', sonarr_series_id='1',
                          sonarr_series_path=str(self.series), sonarr_episodefile_paths=str(self.video),
                          sonarr_episodefile_count='1', sonarr_sourcepath=str(self.root / 'download'),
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

    def test_srrdb_off_preserves_xrel_and_local_nfo_checks(self):
        self.args.dry_run = True
        self.config.update(SRRDB_CHECK='false', FILTERS_JSON='[["nfo","WeebPinn"]]')
        with patch.object(xrel_check, 'fetch', return_value=b'{"dirname":"Series.S01E01-WeebPinn"}') as fetch, \
             patch.object(srrdb_check, 'fetch', side_effect=AssertionError), patch.object(s, 'http_json') as post:
            with self.assertRaisesRegex(ValueError, 'Brauchbare NFO'):
                s.run(self.config, self.event, self.args)
            self.config['FILTERS_JSON'] = '[]'
            s.run(self.config, self.event, self.args)
            self.assertEqual(fetch.call_count, 2)
            post.assert_not_called()
        plan = json.loads(next((self.base / '_events').glob('*/plan.json')).read_text())
        self.assertEqual(plan['transitName'], self.corrected_name)
        self.assertIn('srrDB: Abgleich deaktiviert.', s.LOG_PATH.read_text(encoding='utf-8'))
        self.config['SRRDB_CHECK'] = 'invalid'
        with self.assertRaisesRegex(ValueError, 'SRRDB_CHECK'):
            s.run(self.config, self.event, self.args)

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
                  'Subs/episode.idx': ('Subs/grp-101.idx', b'VobSub index'),
                  'Subs/episode.sub': ('Subs/grp-101.sub', b'VobSub subtitles'),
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
        self.assertEqual({p.relative_to(self.library).as_posix() for p in self.library.rglob('*') if p.is_file()},
                         set(extras) | {self.video.name})
        by_source = {item['original']: item for item in planned['extras']}
        self.assertEqual({p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}, set(extras))
        for original, (target, data) in extras.items():
            item = by_source[str(root / original)]
            self.assertEqual(item['relative'], target)
            self.assertTrue((dest / target).samefile(item['snapshot']))
            self.assertTrue((self.library / original).samefile(item['snapshot']))
            self.assertTrue((root / original).samefile(item['snapshot']))
            self.assertEqual((dest / target).read_bytes(), data)
            self.assertEqual((root / original).read_bytes(), data)

    def test_sfv_only_vobsub_requires_both_snapshots_before_post(self):
        release = self.plan['release']
        self.plan['transitFolder'] = release
        self.plan['videos'][0]['relative'] = 'demo.mkv'
        self.config['XREL_CHECK'] = 'false'
        subs = Path(self.plan['root']) / 'Subs'
        subs.mkdir(parents=True)
        (subs / 'demo.idx').write_bytes(b'# VobSub index file, v7 (do not modify this line!)\n'
                                        b'id: de, index: 0\ntimestamp: 00:00:01:000, filepos: 000000000\n')
        details = {'name': release, 'files': [{'name': 'Subs/demo-subs.sfv', 'crc': '12345678'}],
                   'archived-files': [{'name': 'demo.mkv', 'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        dest = self.base / release
        with patch.object(srrdb_check, 'fetch', return_value=json.dumps(details).encode()), \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            with self.assertRaisesRegex(ValueError, r'fehlender Partner Subs/demo\.sub'):
                s.run(self.config, self.event, self.args)
            post.assert_not_called()
            self.assertFalse(dest.exists())
            self.assertFalse((self.library / 'Subs').exists())
            self.assertFalse(list((self.base / '_state').glob('*.json')))
            (subs / 'demo.sub').write_bytes((b'\x00\x00\x01\xba' + bytes(10) + b'\x00\x00\x01\xbd').ljust(2048, b'\0'))
            s.run(self.config, self.event, self.args)
            post.assert_called_once()
            self.assertEqual(post.call_args.args[1]['Path'], str(dest))
        self.assertIn('srrDB WARNUNG: Untertitel nur lokal geprüft.', s.LOG_PATH.read_text(encoding='utf-8'))
        self.assertTrue((dest / 'demo.mkv').samefile(self.video))
        for name in ('demo.idx', 'demo.sub'):
            self.assertTrue((dest / 'Subs' / name).samefile(subs / name))
            self.assertTrue((self.library / 'Subs' / name).samefile(subs / name))

    def test_corrected_nfo_links_verified_bytes_without_changing_the_download(self):
        release = self.plan['release']
        self.plan['transitFolder'] = release
        self.config['XREL_CHECK'] = 'false'
        root = Path(self.plan['root'])
        root.mkdir()
        source = root / 'local.nfo'
        source.write_bytes(b'local version\r\n')
        original = b'original notes\n'
        details = {'name': release, 'files': [
            {'name': 'grp-101.nfo', 'crc': f'{zlib.crc32(original):08X}'}],
            'archived-files': [{'name': self.original_name, 'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        def fetch(url):
            return original if url.endswith('/grp-101.nfo') else json.dumps(details).encode()
        with patch.object(srrdb_check, 'fetch', side_effect=fetch), \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            self.args.dry_run = True
            s.run(self.config, self.event, self.args)
            self.assertEqual(list(self.library.iterdir()), [self.video])
            self.assertFalse((self.base / release).exists())
            self.assertEqual(source.read_bytes(), b'local version\r\n')
            post.assert_not_called()
            self.args.dry_run = False
            s.run(self.config, self.event, self.args)
            post.assert_called_once()
        snapshot = json.loads(next((self.base / '_events').glob('*/plan.json')).read_text())['extras'][0]['snapshot']
        nfo = self.library / source.name
        self.assertTrue(nfo.samefile(snapshot))
        self.assertTrue(nfo.samefile(self.base / release / 'grp-101.nfo'))
        self.assertEqual(nfo.read_bytes(), original)
        self.assertFalse((self.library / 'grp-101.nfo').exists())
        self.assertFalse(nfo.samefile(source))
        self.assertEqual(source.read_bytes(), b'local version\r\n')

    def test_early_hardlink_survives_download_removal_and_transit_unlink(self):
        self.args.no_extras_confirmed = False
        self.config['XREL_CHECK'] = 'false'
        root = Path(self.plan['root'])
        root.mkdir()
        source = root / 'episode.srt'
        source.write_bytes(b'subtitles')
        early = dict(self.event, sonarr_episodefile_paths='', sonarr_episodefile_sourcefolder=str(root))
        with patch.object(srrdb_check, 'fetch', return_value=b'[]'), \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            s.run(self.config, early, self.args)
            post.assert_not_called()
            snapshot = next((self.base / '_events').glob('*/extras/*.extra'))
            self.assertTrue(source.samefile(snapshot))
            self.assertFalse((self.library / source.name).exists())
            source.unlink()
            root.rmdir()
            s.run(self.config, self.event, self.args)
            post.assert_called_once()
        target = self.library / source.name
        transit = self.base / self.plan['transitFolder'] / source.name
        self.assertTrue(target.samefile(snapshot))
        self.assertTrue(target.samefile(transit))
        transit.unlink()
        self.assertEqual(target.read_bytes(), b'subtitles')

    def test_library_conflict_blocks_both_subtitle_files_and_upload(self):
        self.config['XREL_CHECK'] = 'false'
        root = Path(self.plan['root'])
        root.mkdir()
        (root / 'episode.idx').write_bytes(b'index')
        (root / 'episode.sub').write_bytes(b'current subtitles')
        old = self.library / 'episode.sub'
        old.write_bytes(b'previous subtitles')
        with patch.object(srrdb_check, 'fetch', return_value=b'[]'), patch.object(s, 'http_json') as post:
            with self.assertRaisesRegex(ValueError, 'Namenskonflikt'):
                s.run(self.config, self.event, self.args)
            post.assert_not_called()
        self.assertFalse((self.library / 'episode.idx').exists())
        self.assertEqual(old.read_bytes(), b'previous subtitles')
        self.assertFalse((self.base / self.plan['transitFolder']).exists())
        self.assertFalse(list((self.base / '_state').glob('*.json')))

    def test_loose_blackhole_links_only_the_current_episode_even_at_first_callback(self):
        root = Path(self.plan['root'])
        (root / 'Other').mkdir(parents=True)
        video = root / 'episode.mkv'
        sub = root / 'episode.de.srt'
        sub.write_bytes(b'current')
        (root / 'other.nfo').write_bytes(b'unrelated')
        (root / 'Other' / 'episode.nfo').write_bytes(b'unrelated')
        self.plan['videos'][0]['original'] = str(video)
        self.config.update(BLACKHOLE_BASE=str(root), XREL_CHECK='false')
        self.event.update(sonarr_download_client_type='Usenet Blackhole', sonarr_sourcepath=str(video))
        early = dict(self.event, sonarr_episodefile_paths='', sonarr_episodefile_sourcefolder=str(root),
                     sonarr_episodefile_sourcepath=str(video))
        with patch.object(s, 'blackhole_expected', return_value={'1'}), \
             patch.object(s, 'pack_capture_root', return_value=None), \
             patch.object(srrdb_check, 'fetch', return_value=b'[]'), \
             patch.object(s, 'http_json', return_value={'status': 'queued'}) as post:
            s.run(self.config, early, self.args)
            saved = list(self.base.rglob('*.extra'))
            self.assertEqual(len(saved), 1)
            self.assertTrue(saved[0].samefile(sub))
            s.run(self.config, self.event, self.args)
            post.assert_called_once()
        self.assertTrue((self.library / sub.name).samefile(sub))
        self.assertFalse(list(self.library.rglob('*.nfo')))

    def test_filter_stops_before_library_and_transit_links(self):
        root = Path(self.plan['root'])
        root.mkdir()
        (root / 'episode.srt').write_bytes(b'current')
        with patch.object(s, 'filter_plan', side_effect=ValueError('FILTER: blocked')), \
             patch.object(s, 'http_json') as post, self.assertRaisesRegex(ValueError, 'FILTER'):
            s.run(self.config, self.event, self.args)
        post.assert_not_called()
        self.assertFalse((self.library / 'episode.srt').exists())
        self.assertFalse((self.base / self.plan['transitFolder']).exists())

    def test_pack_with_multiple_season_targets_does_not_guess_where_to_link_extras(self):
        self.config['XREL_CHECK'] = 'false'
        root = Path(self.plan['root'])
        root.mkdir()
        (root / 'pack.nfo').write_bytes(b'pack details')
        second = self.series / 'Season 02' / 'another.mkv'
        second.parent.mkdir()
        second.write_bytes(b'video')
        self.plan['releaseType'] = 'SeasonPack'
        self.plan['videos'].append(dict(imported=str(second), relative='series.s02e01-weebpinn.mkv'))
        self.event.update(sonarr_episodefile_paths=f'{self.video}|{second}', sonarr_episodefile_count='2')
        with patch.object(srrdb_check, 'fetch', return_value=b'[]'), patch.object(s, 'http_json') as post:
            with self.assertRaisesRegex(ValueError, 'Mehrere Zielordner'):
                s.run(self.config, self.event, self.args)
            post.assert_not_called()
        self.assertFalse(list(self.series.rglob('*.nfo')))
        self.assertFalse((self.base / self.plan['transitFolder']).exists())
        self.assertFalse(list((self.base / '_state').glob('*.json')))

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
        self.assertEqual(list(self.library.iterdir()), [self.video])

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

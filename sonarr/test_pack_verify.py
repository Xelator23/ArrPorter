import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from pack_verify import reconstruct
import sonarr_uppollo as api


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / 'inbox' / 'Example.S01.1080p-G'
        self.series = base / 'library' / 'Series'
        self.dest = self.series / 'Season 01'
        job = hashlib.sha256(b'sonarr\n7\ndownload').hexdigest()
        self.spool = base / 'transit' / '_events' / job
        self.extras = self.spool / 'extras'
        for directory in (self.root, self.dest, self.extras):
            directory.mkdir(parents=True)
        self.config = dict(SONARR_URL='https://example.invalid', SONARR_API_KEY='test',
                           TRANSIT_BASE=str(base / 'transit'), BLACKHOLE_BASE=str(self.root.parent))
        self.events, self.episodes, self.history = [], [], []
        for i in range(1, 14):
            source = self.root / f'Example.E{i:03}' / f'video-{i}.mkv'
            source.parent.mkdir()
            path = self.dest / f'Episode {i}.mkv'
            path.write_bytes(b'video')
            self.events.append(dict(sonarr_series_id='7', sonarr_series_title='Series',
                                    sonarr_series_path=str(self.series), sonarr_series_tmdbid='100',
                                    sonarr_download_id='download', sonarr_eventtype='Download',
                                    sonarr_download_client_type='Usenet Blackhole',
                                    sonarr_episodefile_seasonnumber='1', sonarr_episodefile_id=str(i+100),
                                    sonarr_episodefile_episodeids=str(i+300), sonarr_episodefile_episodenumbers=str(i),
                                    sonarr_episodefile_sourcepath=str(source), sonarr_episodefile_path=str(path),
                                    sonarr_episodefile_quality='WEB-1080p', sonarr_episodefile_qualityversion='2'))
            self.episodes.append(dict(id=i+300, seriesId=7, seasonNumber=1, sceneSeasonNumber=1,
                                      episodeNumber=i, hasFile=True, episodeFileId=i+100))
            self.history.append(dict(eventType='downloadFolderImported', downloadId='download', episodeId=i+300,
                                     data=dict(droppedPath=str(source), importedPath=str(path))))
        api.capture_extras(self.root, self.extras)
        self.save()
        self.get = self.enterContext(patch.object(api, 'http_json', side_effect=self.sonarr_get))
        if os.name == 'nt':
            # make_plan normally runs in Linux. Use native test path syntax on Windows.
            self.enterContext(patch.object(api, 'PurePosixPath', Path))

    def save(self):
        for index, row in enumerate(self.events):
            api.write_json(self.spool / f'import-{index}.json', row)
        api.write_json(self.spool / 'latest-event.json', self.events[-1])

    def sonarr_get(self, url, *, headers):
        self.assertEqual(headers, {'X-Api-Key': 'test'})
        if url.endswith('/api/v3/episode?seriesId=7'):
            return self.episodes
        self.assertIn('/api/v3/history?downloadId=download&', url)
        return {'totalRecords': len(self.history), 'records': self.history}

    def verify(self):
        return reconstruct(self.config, self.spool, api)

    def test_scene_numbering_stale_files_and_missing_source(self):
        for i in range(14, 154):
            self.episodes.append(dict(id=300+i, seasonNumber=2, sceneSeasonNumber=1, episodeNumber=i-13))
        self.events += [dict(row, sonarr_episodefile_id=str(500+i), sonarr_episodefile_qualityversion='1')
                        for i, row in enumerate(reversed(self.events))]
        self.save()
        self.history += self.history[:]
        self.history.append(dict(self.history[0], downloadId='different'))
        extra = self.root / 'Example.E001' / 'original.nfo'
        extra.write_bytes(b'Pack NFO')
        api.capture_extras(self.root, self.extras)
        shutil.rmtree(self.root)
        before = {p: p.read_bytes() for p in self.spool.rglob('*') if p.is_file()}
        event, info = self.verify()
        self.assertEqual(self.get.call_count, 2)
        self.assertEqual(info, dict(title='Series', release=self.root.name, season=1, expected=13, scene=153,
                                    videos=13, duplicates=13, extras=1))
        self.assertEqual(event['sonarr_sourcepath'], str(self.root))
        self.assertEqual(event['sonarr_episodefile_episodenumbers'], ','.join(map(str, range(1, 14))))
        self.assertEqual(event['sonarr_episodefile_ids'], '|'.join(map(str, range(101, 114))))
        self.assertEqual(event['sonarr_episodefile_qualityversions'], '|'.join(['2'] * 13))
        self.assertEqual(event['sonarr_release_releasetype'], 'SeasonPack')
        self.assertEqual(event['sonarr_episodefile_count'], '13')
        self.assertEqual(event['sonarr_destinationpath'], str(self.dest))
        self.assertEqual(before, {p: p.read_bytes() for p in self.spool.rglob('*') if p.is_file()})

    def test_nonblackhole_pack_requires_grab_and_exact_history(self):
        for event in self.events:
            event['sonarr_download_client_type'] = 'SABnzbd'
        self.save()
        with self.assertRaisesRegex(ValueError, 'Grab'):
            self.verify()
        grab = dict(sonarr_eventtype='Grab', sonarr_download_id='download', sonarr_series_id='7',
                    sonarr_release_title=self.root.name, sonarr_release_seasonnumber='1',
                    sonarr_release_releasetype='SeasonPack', sonarr_release_indexer='Example')
        api.write_json(self.spool / 'grab.json', grab)
        with self.assertRaisesRegex(ValueError, 'Grab-Historie'):
            self.verify()
        self.history += [dict(eventType='grabbed', downloadId='download', episodeId=e['id']) for e in self.episodes]
        event, _ = self.verify()
        self.assertEqual(event['sonarr_release_indexer'], 'Example')
        for field, value in (('sonarr_release_releasetype', 'SingleEpisode'), ('sonarr_download_id', 'other'),
                             ('sonarr_release_title', 'another.S01'), ('sonarr_release_seasonnumber', '2')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                api.write_json(self.spool / 'grab.json', dict(grab, **{field: value}))
                self.verify()

    def test_partial_or_genuinely_longer_season(self):
        self.episodes.append(dict(id=999, seasonNumber=1, episodeNumber=14))
        with self.assertRaisesRegex(ValueError, '14 reguläre'):
            self.verify()
        self.episodes.pop()
        self.events[0] = dict(self.events[1], sonarr_isupgrade='True')
        self.save()
        with self.assertRaisesRegex(ValueError, '12 gemeldete'):
            self.verify()

    def test_equivalent_and_conflicting_repetitions(self):
        self.events.append(dict(self.events[0], sonarr_isupgrade='True'))
        self.save()
        self.assertEqual(self.verify()[1]['duplicates'], 1)
        for fields in (dict(sonarr_episodefile_quality='WEB-720p'),
                       dict(sonarr_episodefile_id='999', sonarr_episodefile_path=str(self.dest / 'other.mkv')),
                       dict(sonarr_episodefile_sourcepath=str(self.root / 'other.mkv')),
                       dict(sonarr_episodefile_id='102'), dict(sonarr_download_id='another'),
                       dict(sonarr_episodefile_seasonnumber='2'), dict(sonarr_episodefile_episodeids='301,302')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.events[-1] = dict(self.events[0], **fields)
                self.save()
                self.verify()

    def test_reject_swapped_history_or_stale_file(self):
        for field, value in (('episodeFileId', 999), ('seriesId', 8), ('hasFile', False)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                with patch.dict(self.episodes[0], {field: value}):
                    self.verify()
        self.history[0]['episodeId'], self.history[1]['episodeId'] = 302, 301
        with self.assertRaisesRegex(ValueError, 'Importhistorie'):
            self.verify()
        self.history.pop()
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_videos_and_shared_files(self):
        first, second = self.dest / 'Episode 1.mkv', self.dest / 'Episode 2.mkv'
        first.unlink()
        with self.assertRaises(ValueError):
            self.verify()
        os.link(second, first)
        with self.assertRaisesRegex(ValueError, 'Videodateien'):
            self.verify()

    def test_missing_corrupt_or_unconfirmed_extras(self):
        api.capture_marker(self.root, self.extras).unlink()
        episode = self.root / 'Example.E001'
        api.capture_extras(episode, self.extras)
        with self.assertRaisesRegex(ValueError, 'Pack-Hauptordner'):
            self.verify()
        api.capture_extras(self.root, self.extras)
        (episode / 'new.sub').write_bytes(b'subs')
        api.capture_extras(episode, self.extras)
        with self.assertRaisesRegex(ValueError, 'Extras'):
            self.verify()
        api.capture_extras(self.root, self.extras)
        next(self.extras.glob('*.extra')).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.verify()

    def test_invalid_empty_capture_is_not_treated_as_no_extras(self):
        marker = api.capture_marker(self.root, self.extras)
        api.write_json(marker, dict(root=str(self.root), complete=True, files={}))
        with self.assertRaisesRegex(ValueError, 'Dateiliste'):
            self.verify()
        self.get.assert_not_called()

    def test_same_download_foreign_folder(self):
        self.events[0]['sonarr_episodefile_sourcepath'] = str(self.root.parent / 'Another.S01' / 'other.mkv')
        self.save()
        with self.assertRaisesRegex(ValueError, 'Pfad'):
            self.verify()
        self.get.assert_not_called()

    def test_repeated_single_episode_does_not_make_a_pack(self):
        for path in self.spool.glob('import-*.json'):
            path.unlink()
        self.events = [self.events[0], dict(self.events[0], sonarr_isupgrade='True')]
        self.episodes = self.episodes[:1]
        self.history = self.history[:1]
        self.save()
        with self.assertRaisesRegex(ValueError, 'zwei verschiedene'):
            self.verify()
        self.get.assert_not_called()

    def test_bad_release_folder_and_loose_video(self):
        for name in ('Series', 'Series.S01E01', 'Series.S02', 'Series.S01-S02', 'Series.S01.E01', 'Series.S01-04', ''):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Blackhole'):
                self.events[-1]['sonarr_episodefile_sourcepath'] = str(self.root.parent / name / 'video.mkv')
                self.save()
                self.verify()
        self.get.assert_not_called()

    def test_wrong_job_or_latest_event(self):
        for changes in (dict(sonarr_episodefile_paths='already-complete'), dict(sonarr_download_id='other'),
                        dict(sonarr_episodefile_id='unexpected')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                api.write_json(self.spool / 'latest-event.json', dict(self.events[-1], **changes))
                self.verify()
        self.get.assert_not_called()

    def test_api_details_not_in_error(self):
        self.get.side_effect = OSError('secret')
        with self.assertRaises(ValueError) as error:
            self.verify()
        self.assertNotIn('secret', str(error.exception))


if __name__ == '__main__':
    unittest.main()

import io
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError

import radarr_release as resolver


class ReleaseTests(unittest.TestCase):
    release = 'Example.Saga.The.Legends.Ends.2014.German.1080p.BluRay.x264-SCENE'
    other = 'Example.Saga.Part.Two.2014.German.1080p.BluRay.x264-SCENE'
    short = 'scene-extleen_1080p'
    history = 'history/movie?movieId=17'

    def setUp(self):
        self.root = Path.cwd().resolve()
        self.event = dict(radarr_movie_id='17', radarr_movie_title='Example Saga 3: The Legend Ends',
                          radarr_movie_year='2014', radarr_download_id='Import-X1',
                          radarr_download_client='Client A',
                          radarr_moviefile_path=str(self.root / 'library' / 'Film (2014) [x264]-SCENE.mkv'),
                          RADARR_URL='https://radarr.invalid', RADARR_API_KEY='offline')
        self.source('movies', self.short)
        # All service calls are injected. Unexpected requests fail the test.
        self.read = Mock(side_effect=[])
        self.lookup = Mock(side_effect=[])

    def source(self, folder, stem):
        directory = self.root / 'inbox' / folder
        self.event.update(radarr_moviefile_sourcefolder=str(directory),
                          radarr_moviefile_sourcepath=str(directory / (stem + '.mkv')))

    def resolve(self, scope='shared'):
        return resolver.resolve(self.event, scope, read=self.read, lookup=self.lookup)

    def test_release_shape_and_safe_names(self):
        for value in (self.release, 'Title.1080p-snk', 'Example.2160p.WEB-DL.H265-Demo-Team',
                      'Film.DVDRip.x264-DEMO'):
            self.assertTrue(resolver.full_release(value), value)
        for value in (None, '', self.short, 'scene-saga-1080p', 'movies', 'Film.2014-GROUP',
                      'Example.2014.1080p.WEB-DL.H264',
                      '../' + self.release, self.release + '\n', 'x' * 201 + self.release):
            self.assertFalse(resolver.full_release(value), value)

    def test_radarr_names_have_priority_over_directory_and_stem(self):
        self.source(self.other, self.short)
        for field in ('radarr_moviefile_scenename', 'radarr_release_title',
                      'radarr_download_client_release_title', 'radarr_download_title'):
            with self.subTest(field=field), patch.dict(self.event, {field: self.release + '.MKV'}):
                self.assertEqual(self.resolve('release'), (self.release, 'Radarr'))
        self.event.update(radarr_moviefile_scenename=self.short, radarr_release_title=self.release)
        self.assertEqual(self.resolve('unknown'), (self.release, 'Radarr'))

    def test_original_directory_or_complete_video_name(self):
        self.source(self.release, self.short)
        self.event['radarr_moviefile_scenename'] = self.short
        for scope in ('unknown', 'release'):
            self.assertEqual(self.resolve(scope), (self.release, 'Downloadordner'))
        self.source(self.other, self.release)
        self.assertEqual(self.resolve('shared'), (self.release, 'Dateiname'))

    def test_rejects_unsafe_path_and_conflicting_metadata(self):
        with patch.dict(self.event, radarr_moviefile_sourcefolder=str(self.root / 'other')):
            with self.assertRaisesRegex(ValueError, 'Originalvideo'):
                self.resolve()
        with patch.dict(self.event, radarr_release_title='../' + self.release):
            with self.assertRaisesRegex(ValueError, 'Unsicherer'):
                self.resolve()
        self.event.update(radarr_release_title=self.release, radarr_download_client_release_title=self.other)
        with self.assertRaisesRegex(ValueError, 'Mehrere Release-Namen'):
            self.resolve()

    def test_history_matches_only_complete_download_id_movie_and_client(self):
        match = dict(downloadId='import-x1', movieId=17, sourceTitle=self.release)
        self.read.side_effect = [[dict(match, downloadId='import-x10', sourceTitle=self.other),
                                  dict(match, movieId=18, sourceTitle=self.other),
                                  dict(match, downloadClient='Client B', sourceTitle=self.other),
                                  match, dict(match, sourceTitle=self.release.lower())]]
        self.assertEqual(self.resolve(), (self.release, 'Radarr-API'))
        self.read.assert_called_once_with(self.event, self.history)

    def test_history_conflict_stops_before_queue_or_search(self):
        self.read.side_effect = [[dict(downloadId='import-x1', movieId=17, sourceTitle=name)
                                  for name in (self.release, self.other)]]
        with self.assertRaisesRegex(ValueError, 'Mehrere Release-Namen'):
            self.resolve()
        self.read.assert_called_once_with(self.event, self.history)

    def test_unmatched_queue_item_after_first_page(self):
        match = dict(downloadId='Import-X1', title=self.release, movieId=None, downloadClient='Client A')
        page1 = [dict(match, movieId=18, title=self.other), dict(match, downloadClient='B', title=self.other)]
        page1 += [dict(downloadId=f'Import-X1{i}', title=self.other) for i in range(98)]
        self.read.side_effect = [[dict(downloadId='Import-X1', sourceTitle=self.short)],
                                 dict(totalRecords=101, records=page1),
                                 dict(totalRecords=101, records=[match])]
        self.assertEqual(self.resolve('unknown'), (self.release, 'Radarr-API'))
        self.assertEqual(self.read.call_args_list, [call(self.event, self.history)] + [
            call(self.event, f'queue?includeUnknownMovieItems=true&page={p}&pageSize=100') for p in (1, 2)])

    def test_queue_must_check_later_pages_for_conflicts(self):
        match = dict(downloadId='Import-X1', title=self.release, movieId=0)
        self.read.side_effect = [[], dict(totalRecords=101, records=[match] + [{}] * 99),
                                 dict(totalRecords=101, records=[dict(match, title=self.other)])]
        with self.assertRaisesRegex(ValueError, 'Mehrere Release-Namen'):
            self.resolve()

    def test_invalid_or_incomplete_responses_are_not_an_empty_queue(self):
        first = dict(totalRecords=101, records=[{}] * 100)
        for replies in ([{}], [[], {}], [[], dict(totalRecords=1, records=['bad'])],
                        [[], dict(totalRecords='0', records=[])],
                        [[], dict(totalRecords=-1, records=[])],
                        [[], dict(totalRecords=1, records=[])],
                        [[], first, dict(totalRecords=101, page=1, records=[{}])],
                        [[], first, dict(totalRecords=102, page=2, records=[{}, {}])],
                        [[], *[dict(totalRecords=501, records=[{}] * 100) for _ in range(5)]]):
            self.read.side_effect = replies
            with self.assertRaisesRegex(ValueError, 'Blackhole:'):
                self.resolve()
        self.lookup.assert_not_called()

    def test_lookup_receives_library_video_group_and_radarr_movie(self):
        for updates, expected in (({'radarr_moviefile_releasegroup': 'Explicit'}, 'Explicit'),
                                  ({'radarr_moviefile_releasegroup': 'NoGroup',
                                    'radarr_release_releasegroup': 'Other'}, 'Other'),
                                  ({'radarr_moviefile_releasegroup': 'Unknown'}, 'SCENE'),
                                  ({'radarr_moviefile_path': str(self.root / 'movie.mkv')}, 'scene')):
            with self.subTest(group=expected), patch.dict(self.event, updates):
                self.read.side_effect = [[], dict(totalRecords=0, records=[])]
                self.lookup.side_effect = [self.release]
                self.assertEqual(self.resolve(), (self.release, 'srrDB-CRC32'))
                self.lookup.assert_called_with('Example Saga 3: The Legend Ends', '2014', expected,
                                               Path(self.event['radarr_moviefile_path']))

    def test_unresolved_short_stem_and_unsafe_lookup_never_pass(self):
        self.event.pop('RADARR_API_KEY')
        for response, message in [(None, 'Kein vollständiger'), ('../' + self.release, 'Unsicherer'),
                                  (ValueError('srrDB: Mehrere Releases.'), 'Mehrere Releases')]:
            self.lookup.side_effect = [response]
            with self.assertRaisesRegex(ValueError, message):
                self.resolve()
        self.read.assert_not_called()

    def test_disabled_search_keeps_loose_files_but_stops_short_identifiers(self):
        self.event.update(SRRDB_CHECK='false', RADARR_URL='')
        for scope in ('shared', 'unknown', 'release'):
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, 'Kein vollständiger'):
                self.resolve(scope)
        self.source('movies', 'Ordinary Movie')
        self.event['radarr_release_title'] = 'movies'
        self.assertEqual(self.resolve(), ('Ordinary Movie', 'Lokaler Name'))
        self.lookup.assert_not_called()

    @patch('radarr_release.urllib.request.build_opener')
    def test_radarr_api_uses_configured_instance_and_does_not_follow_redirects(self, opener):
        request = opener.return_value.open
        request.side_effect = [io.BytesIO(b'[]'), HTTPError('https://radarr.invalid', 302, 'Found',
                                                            {'Location': 'https://other.invalid'}, None)]
        with self.assertRaisesRegex(ValueError, 'Radarr-Abfrage fehlgeschlagen'):
            resolver.resolve(self.event, 'shared', lookup=self.lookup)
        self.assertEqual(request.call_count, 2)
        for sent in request.call_args_list:
            req = sent.args[0]
            self.assertTrue(req.full_url.startswith('https://radarr.invalid/api/v3/'))
            self.assertEqual(req.get_header('X-api-key'), 'offline')
        handler = opener.call_args.args[0]
        self.assertIsNone(handler.redirect_request(None, None, 302, '', {}, 'https://other.invalid'))

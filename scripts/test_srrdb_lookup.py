import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from srrdb_lookup import find_release, MAX_DETAILS


class ReleaseSearchTests(unittest.TestCase):
    movie = 'Example Saga 3: The Legend Ends'
    release = 'Example.Saga.The.Legends.Ends.2014.German.1080p.BluRay.x264-SCENE'
    search_url = 'https://api.srrdb.com/v1/search/example/scene'
    details_url = 'https://api.srrdb.com/v1/details/'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.video = Path(tmp.name) / 'private library name.mkv'
        self.video.write_bytes(b'abc')
        self.metadata = {}
        self.calls = []
        self.add_release(self.release)

    def add_release(self, name, size=3, crc='352441C2'):
        self.metadata[name] = {
            'name': name,
            'files': [{'name': 'Sample/short.mkv'}, {'name': 'short-sample.mkv'},
                      {'name': 'short.nfo'}, {'name': 'Subs/extra.srr'}],
            'archived-files': [{'name': 'short.mkv', 'size': size, 'crc': crc}],
        }

    def read(self, url):
        self.calls.append(url)
        if url == self.search_url:
            data = {'results': [{'release': n} for n in self.metadata],
                    'resultsCount': len(self.metadata), 'warnings': []}
        else:
            self.assertTrue(url.startswith(self.details_url))
            data = self.metadata[url[len(self.details_url):]]
        return json.dumps(data).encode()

    def lookup(self):
        return find_release(self.movie, '2014', 'Scene', self.video, read=self.read)

    def test_selects_verified_movie_despite_title_difference(self):
        self.add_release('Example.Saga.2.2014.1080p-SCENE', crc='00000000')
        self.add_release(self.release.replace('1080p', '720p'), size=2)
        self.add_release(self.release.replace('2014', '20140'))
        self.add_release(self.release.replace('2014', '2013'))
        self.add_release(self.release.replace('SCENE', 'OTHERSCENE'))
        self.add_release(self.release.replace('Example', 'Other'))
        self.metadata[self.release]['name'] = self.release.lower()
        with patch('srrdb_check.file_crc', return_value=0x352441C2) as crc:
            self.assertEqual(self.lookup(), self.release.lower())
        crc.assert_called_once_with(self.video)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.video.read_bytes(), b'abc')

    def test_no_candidates_does_not_read_video(self):
        self.metadata.clear()
        self.video.unlink()
        self.assertIsNone(self.lookup())
        self.add_release('Example.Saga.2012.1080p-SCENE')
        self.assertIsNone(self.lookup())
        self.assertEqual(self.calls, [self.search_url] * 2)

    def test_missing_or_unsafe_clues_never_sent(self):
        for title, year, group in [(self.movie, None, 'SCENE'), ('', 2014, 'SCENE'),
                                   ('/data/private', 2014, 'SCENE'), ('Movie', 2014, 'X/..'),
                                   ('Movie', 2014, None), ('Movie', 2014, 'http://example')]:
            with self.subTest(title=title, year=year, group=group):
                self.assertIsNone(find_release(title, year, group, self.video, read=self.read))
        self.assertFalse(self.calls)

    def test_crc_and_size_are_both_required(self):
        for size, crc, message in [(3, '00000000', 'CRC32'), (4, '352441C2', 'Größe'),
                                   (3, None, 'CRC32'), (True, '352441C2', 'Größe')]:
            with self.subTest(size=size, crc=crc):
                self.add_release(self.release, size, crc)
                with self.assertRaisesRegex(ValueError, 'srrDB: .*' + message):
                    self.lookup()

    def test_rejects_two_identical_mkvs_in_different_releases(self):
        self.add_release('Example.Saga.2014.REPACK.1080p-SCENE')
        with self.assertRaisesRegex(ValueError, 'Mehrere Releases'):
            self.lookup()

    def test_rejects_missing_candidate_even_after_a_valid_match(self):
        self.metadata['Example.Zzz.2014.1080p-SCENE'] = []
        with self.assertRaisesRegex(ValueError, 'Suchtreffers fehlen'):
            self.lookup()

    def test_candidate_with_multiple_videos_is_not_a_movie_match(self):
        self.metadata[self.release]['files'].append(
            {'name': 'other.mkv', 'size': 3, 'crc': '352441C2'})
        with self.assertRaisesRegex(ValueError, 'Haupt-MKV'):
            self.lookup()

    def test_incomplete_or_invalid_search_cannot_select_a_release(self):
        rows = [{'release': self.release}]
        for payload in [[], {}, {'results': rows}, {'results': rows, 'resultsCount': 2},
                        {'results': rows, 'resultsCount': 1, 'warnings': ['truncated']},
                        {'results': [{}], 'resultsCount': 1}]:
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, '^srrDB:'):
                find_release(self.movie, 2014, 'SCENE', self.video,
                             read=lambda url: json.dumps(payload).encode())

    def test_limits_queries_before_fetching_details(self):
        for i in range(MAX_DETAILS):
            self.add_release(f'Example.Saga.{i}.2014.1080p-SCENE')
        with self.assertRaisesRegex(ValueError, 'Zu viele'):
            self.lookup()
        self.assertEqual(self.calls, [self.search_url])

    def test_rejects_unsafe_candidate_before_asking_for_details(self):
        self.add_release('Example.Saga/Other.2014.1080p-SCENE')
        with self.assertRaisesRegex(ValueError, 'Unsicherer'):
            self.lookup()
        self.assertEqual(self.calls, [self.search_url])

    def test_rejects_mutation_during_lookup(self):
        def change_movie(path):
            path.write_bytes(b'changed')
            return 0x352441C2

        with patch('srrdb_check.file_crc', side_effect=change_movie):
            with self.assertRaisesRegex(ValueError, 'verändert'):
                self.lookup()

"""Offline dashboard tests. No credentials, real images or network services required."""
import contextlib
from email.message import Message
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import ui_media as media
import client_label
import ui_activity


JOB = 'a' * 64
CONNECTIONS = {
    'sonarr-anime': {'SONARR_URL': 'http://series.invalid/base/', 'SONARR_API_KEY': 'series-key'},
    'radarr': {'RADARR_URL': 'https://movie.invalid', 'RADARR_API_KEY': 'movie-key'},
}
POSTER = {'coverType': 'poster', 'url': '/MediaCover/24/poster.jpg?h=123'}
SERIES = {'id': 24, 'tvdbId': 120, 'title': 'Serie aus der Mediathek', 'year': 2018,
          'images': [POSTER], 'seasons': [
              {'seasonNumber': 2, 'images': [dict(POSTER, url='/base/MediaCover/24/season-2.jpg')]},
              {'seasonNumber': 1, 'images': [dict(POSTER, url='/base/MediaCover/24/season-1.jpg')]}]}
MOVIE = {'id': 24, 'tmdbId': 123, 'title': 'Ein Film', 'year': 2019, 'images': [POSTER]}
SONARR = dict(instance='sonarr-anime', service='sonarr', job=JOB, title='Alt', season=1, _library=(24, 120))
RADARR = dict(instance='radarr', service='radarr', job=JOB, title='Alt', _library=(24, 123))


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.cache = media.Media()
        self.addCleanup(self.cache._executor.shutdown, wait=True)

    def settle(self, sample, connections=CONNECTIONS):
        # Wait only for our fake API calls, including a possible second pass after the history lookup.
        end = time.monotonic() + 3
        while time.monotonic() < end:
            revision = self.cache.revision
            rows = [dict(row) for row in sample]
            self.cache.enrich(rows, connections)
            with self.cache._lock:
                if not self.cache._pending and revision == self.cache.revision:
                    return rows
            time.sleep(.005)
        self.fail('Background metadata request did not settle')

    def test_id_capture_and_no_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / '_logs').mkdir()
            label = io.StringIO()
            env = dict(radarr_movie_id='24', radarr_movie_tmdbid='123', radarr_movie_title='Film')
            with contextlib.redirect_stdout(label), patch.dict(os.environ, env, clear=True):
                client_label.radarr_labels()
            (root / '_logs' / (JOB + '.log')).write_text('START: Test, Job=' + JOB + '\n' + label.getvalue())
            row, = ui_activity.snapshot({'radarr': root})['jobs']
            self.assertEqual(row['_library'], (24, 123))
            folder = root / '_events' / JOB
            folder.mkdir(parents=True)
            (folder / 'latest-event.json').write_text(json.dumps({'sonarr_series_id': '24',
                                                                  'sonarr_series_tvdbid': '120'}))
            show, = ui_activity.snapshot({'sonarr': root})['jobs']
            self.assertEqual(show['_library'], (24, 120))
            self.cache.enrich([row, show], {})
            self.assertNotIn('_library', json.dumps([row, show]))
            self.assertNotIn(str(root), json.dumps([row, show]))

    def test_metadata_never_delays_dashboard_and_deduplicates(self):
        pause = threading.Event()
        requested = threading.Event()

        def mock(*args):
            requested.set()
            pause.wait(3)
            return MOVIE

        with patch.object(media, '_json', side_effect=mock) as get:
            initial = dict(RADARR)
            self.cache.enrich([initial], CONNECTIONS)
            self.assertTrue(requested.wait(1))
            self.assertEqual(self.cache.revision, 0)
            self.assertNotIn('_library', initial)
            self.assertEqual(initial['title'], 'Alt')
            pause.set()
            rows = self.settle([RADARR, dict(RADARR, job='b'*64)])
            get.assert_called_once_with('https://movie.invalid', 'movie-key', 'movie/24')
            for row in rows:
                self.assertEqual((row['title'], row['year']), ('Ein Film', 2019))
                self.assertTrue(row['cover'] and row['titleFromLibrary'])
                self.assertNotIn('movie-key', json.dumps(row))

    def test_local_season_poster_then_series_then_icon(self):
        with patch.object(media, '_json', return_value=SERIES) as get:
            row, = self.settle([SONARR])
            get.assert_called_once_with('http://series.invalid/base/', 'series-key',
                                        'series/24?includeSeasonImages=true')
            self.assertTrue(row['cover'])
        image = b'\xff\xd8\xfftest'
        with patch.object(media, '_request', side_effect=[ValueError(), (image, {})]) as fetch:
            for _ in range(2):
                self.assertEqual(self.cache.cover('sonarr-anime', JOB, CONNECTIONS), (image, 'image/jpeg'))
            self.assertEqual([call.args[1] for call in fetch.call_args_list],
                             ['/api/v3/mediacover/24/season-1.jpg', '/api/v3/mediacover/24/poster-500.jpg'])
            self.assertTrue(all(call.args[2] == {'X-Api-Key': 'series-key'} for call in fetch.call_args_list))
            self.assertIsNone(self.cache.cover('radarr', JOB, CONNECTIONS))
            self.assertIsNone(self.cache.cover('sonarr-anime', 'b'*64, CONNECTIONS))
        self.cache.enrich([], CONNECTIONS)
        self.assertIsNone(self.cache.cover('sonarr-anime', JOB, CONNECTIONS))

    def test_separate_instances_and_key_rotation_revoke_cache(self):
        connections = dict(CONNECTIONS, **{'radarr-4k': dict(CONNECTIONS['radarr'], RADARR_API_KEY='4k-key')})
        with patch.object(media, '_json', side_effect=lambda url, key, path:
                          dict(MOVIE, title='Vier K' if key == '4k-key' else 'Original')):
            rows = self.settle([RADARR, dict(RADARR, instance='radarr-4k')], connections)
            self.assertEqual([r['title'] for r in rows], ['Original', 'Vier K'])
        with patch.object(media, '_request', return_value=(b'<svg onload="user()">', {})) as fetch:
            self.assertIsNone(self.cache.cover('radarr-4k', JOB, connections))
            self.assertEqual(fetch.call_count, 2)
            self.assertIsNone(self.cache.cover('radarr-4k', JOB, connections))
            self.assertEqual(fetch.call_count, 2)
            rotated = {'radarr': dict(CONNECTIONS['radarr'], RADARR_API_KEY='other')}
            self.assertIsNone(self.cache.cover('radarr', JOB, rotated))
            self.assertEqual(fetch.call_count, 2)

    def test_exact_history_hash_resolves_old_movie_and_falls_back_when_offline(self):
        job = hashlib.sha256(b'xyz\n/data/Film.mkv\n').hexdigest()
        record = dict(downloadId='XYZ', movieId=24, movie=MOVIE, eventType='downloadFolderImported',
                      data={'importedPath': '/data/Film.mkv'})
        with patch.object(media.ui_radarr, '_read', return_value=[record]) as read, \
                patch.object(media, '_json', side_effect=TimeoutError('private')) as get:
            old = dict(service='radarr', job=job, title='Alt', legacyMovie=True)
            good, missing = self.settle([old, dict(old, job=JOB)])
            self.assertEqual(good['title'], 'Ein Film')
            self.assertTrue(good['titleFromHistory'])
            self.assertNotIn('legacyMovie', missing)
            self.assertEqual(missing['title'], 'Alt')
            read.assert_called_once()
            get.assert_called_once()

    def test_mismatched_ids_and_malformed_and_remote_posters(self):
        for result in (None, {}, dict(MOVIE, id=1), dict(MOVIE, tmdbId=987),
                       dict(MOVIE, title='/private'), dict(MOVIE, title='Reflected key')):
            with patch.object(media, '_json', return_value=result):
                self.assertIsNone(media._lookup('url', 'key', 'radarr', 24, 123, None))
        for url in ('https://remote.invalid/path', '/MediaCover/99/season.png',
                    '/MediaCover/24/../../private', '/MediaCover/24/%2Fprivate', '/MediaCover/24/test.svg'):
            self.assertIsNone(media._poster([dict(POSTER, url=url)], 24))
        with patch.object(media, '_json', return_value=[MOVIE]) as get:
            self.assertEqual(media._lookup('url', 'key', 'radarr', None, 123, None)[0]['title'], 'Ein Film')
            get.assert_called_once_with('url', 'key', 'movie?tmdbId=123')
            get.return_value = [MOVIE, MOVIE]
            self.assertIsNone(media._lookup('url', 'key', 'radarr', None, 123, None))

    def test_artwork_cache_expiry_and_memory_bound(self):
        image = b'\xff\xd8\xfftest'
        with patch.object(media, '_json', return_value=MOVIE):
            self.settle([RADARR])
        with patch.object(media, '_request', return_value=(image, {})) as get:
            self.assertEqual(self.cache.cover('radarr', JOB, CONNECTIONS), (image, 'image/jpeg'))
            with patch.object(media.time, 'monotonic', return_value=time.monotonic() + 1801), \
                    patch.object(media, 'CACHE_BYTES', len(image)-1):
                self.assertEqual(self.cache.cover('radarr', JOB, CONNECTIONS), (image, 'image/jpeg'))
                self.assertEqual(get.call_count, 2)
                self.assertEqual(self.cache._image_bytes, 0)
                self.assertFalse(self.cache._images)

    def test_title_language_is_explicit_and_updates_cached_jobs(self):
        de = dict(language={'name': 'German'}, title='Deutsche Serie')
        en = dict(language='en-GB', title='English series')
        series = dict(SERIES, originalTitle='原作', translations=[de, en, de])
        for language, expected in (('library', SERIES['title']), ('de', 'Deutsche Serie'),
                                   ('en', 'English series'), ('original', '原作')):
            connections = {'sonarr-anime': dict(CONNECTIONS['sonarr-anime'], TITLE_LANGUAGE=language)}
            with self.subTest(language=language), patch.object(media, '_json', return_value=series):
                row, = self.settle([SONARR], connections)
                self.assertEqual(row['title'], expected)
                self.assertTrue(row['cover'])
        for alts in ([de, dict(de, title='Anderer Titel')], [en], [dict(de, title='/private')]):
            with patch.object(media, '_json', return_value=dict(series, translations=alts)):
                label, _ = media._lookup('url', 'key', 'sonarr', 24, 120, 1, 'de')
                self.assertEqual(label['title'], SERIES['title'])

    def test_radarr_language_endpoint_requires_one_matching_id(self):
        movie = dict(MOVIE, title='A Film')
        for result, expected in (([movie], 'A Film'), ([movie, movie], MOVIE['title']),
                                 ([dict(movie, id=1)], MOVIE['title']),
                                 ([dict(movie, tmdbId=12)], MOVIE['title']), (OSError(), MOVIE['title'])):
            with patch.object(media, '_json', side_effect=[MOVIE, result]) as read:
                label, _ = media._lookup('url', 'key', 'radarr', 24, 123, None, 'en')
                self.assertEqual(label['title'], expected)
                self.assertEqual(read.call_args.args[-1], 'movie?tmdbId=123&languageId=1')


class ConnectionsTests(unittest.TestCase):
    def test_arr_status_no_redirect_and_no_auth_in_path(self):
        fields = CONNECTIONS['sonarr-anime']
        with patch.object(media.http.client, 'HTTPConnection') as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"appName":"Sonarr","version":"4.0"}'
            self.assertIn('Sonarr', media.test_connection('sonarr', fields))
            request = conn.return_value.request.call_args
            self.assertEqual(request.args, ('GET', '/base/api/v3/system/status'))
            self.assertEqual(request.kwargs['headers']['X-Api-Key'], 'series-key')
            response.status = 302
            with self.assertRaises(ValueError):
                media.test_connection('sonarr', fields)
            self.assertEqual(conn.call_count, 2)
            response.status = 200
            response.read.return_value = b'{"appName":"Radarr","version":"4.0"}'
            with self.assertRaises(ValueError):
                media.test_connection('sonarr', fields)
            response.read.return_value = b'x' * (2 * 1024 * 1024 + 1)
            with self.assertRaises(ValueError):
                media.test_connection('sonarr', fields)

    def test_no_raw_errors_or_private_urls(self):
        for url in ('file:///not-allowed', 'http://user:pass@private.invalid', 'http://bad#x',
                    'http://host.invalid?apikey=private', 'http://host/../status', 'http://host/\n'):
            with self.assertRaises(ValueError) as error, patch.object(media.http.client, 'HTTPConnection') as conn:
                media.test_connection('radarr', {'RADARR_URL': url, 'RADARR_API_KEY': 'secret'})
            conn.assert_not_called()
            self.assertNotIn('secret', str(error.exception))
            self.assertNotIn('private', str(error.exception))

    def test_up_pollo_uses_existing_upload_free_probe(self):
        fields = dict(UPPOLLO_URL='http://uppollo.invalid/api/upload', API_KEY='secret')
        with patch.object(media.uppollo_connection_test, 'check_connection', return_value='OK') as probe:
            self.assertIn('Kein Upload', media.test_connection('uppollo', fields))
            probe.assert_called_once_with(fields, send=media._uppollo_request)
        with patch.object(media.uppollo_connection_test, 'check_connection', side_effect=ValueError('secret')):
            with self.assertRaises(ValueError) as error:
                media.test_connection('uppollo', fields)
            self.assertNotIn('secret', str(error.exception))

    def test_qbit_session_is_confirmed_and_logged_out(self):
        fields = dict(QBIT_URL='http://qbit.invalid:8080', QBIT_USER='user', QBIT_PASS='password')
        headers = Message()
        headers['Set-Cookie'] = 'QBT_SID_8080=value; HttpOnly; path=/'
        with patch.object(media, '_request', side_effect=[(b'', headers), (b'v5.2.0', {}), (b'', {})]) as request:
            self.assertIn('erreichbar', media.test_connection('qbit', fields))
            self.assertEqual([c.args[1] for c in request.call_args_list],
                             ['/api/v2/auth/login', '/api/v2/app/version', '/api/v2/auth/logout'])
            self.assertEqual(request.call_args_list[1].args[2]['Cookie'], 'QBT_SID_8080=value')
        with patch.object(media, '_request', return_value=(b'Fails.', headers)):
            with self.assertRaises(ValueError):
                media.test_connection('qbit', fields)

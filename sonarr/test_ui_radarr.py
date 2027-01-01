"""Synthetic Radarr history and local job IDs only. Never read a live config or connect to Radarr."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import recovery_ui as ui
import ui_radarr as history


JOB = hashlib.sha256(b'abc-123\n/data/Films/Demo.mkv\n').hexdigest()
IMPORT = dict(downloadId='ABC-123', eventType='downloadFolderImported', movieId=4,
              data={'importedPath': '/data/Films/Demo.mkv', 'indexer': 'private.invalid'},
              movie={'id': 4, 'title': 'Leuchtturm', 'year': 2018, 'path': '/private'})


class MovieHistoryTests(unittest.TestCase):
    def test_exact_identity_duplicate_and_ambiguous_history(self):
        labels = history._index([IMPORT, IMPORT, dict(IMPORT, eventType='grabbed'),
                                 dict(IMPORT, downloadId='other'),
                                 dict(IMPORT, data={'importedPath': '/a/different/Film.mkv'})])
        self.assertEqual(labels[JOB], dict(title='Leuchtturm', year=2018))
        self.assertNotIn('private', json.dumps(labels))
        self.assertEqual(len(labels), 3)
        other = dict(IMPORT, movie=dict(IMPORT['movie'], title='Keine Zuordnung'))
        self.assertNotIn(JOB, history._index([IMPORT, other, IMPORT]))
        for bad in (dict(IMPORT, movieId=8), dict(IMPORT, downloadId=''),
                    dict(IMPORT, movieId=None, movie={'title':'Fehlende Kennung'}),
                    dict(IMPORT, data={'droppedPath': '/data/Films/Demo.mkv'}),
                    dict(IMPORT, data={'importedPath': 'Demo.mkv'}),
                    dict(IMPORT, movie=dict(IMPORT['movie'], title='https://private.invalid')),
                    dict(IMPORT, eventType='grabbed'), {}, None):
            self.assertEqual(history._index([bad]), {})

    def test_get_only_bounded_no_redirect(self):
        with patch.object(history.http.client, 'HTTPConnection') as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({'records': [IMPORT]}).encode()
            self.assertEqual(history._read('http://radarr.invalid:7878/base/', 'test'), [IMPORT])
            method, path = connection.return_value.request.call_args.args
            self.assertEqual(method, 'GET')
            self.assertTrue(path.startswith('/base/api/v3/history?'))
            self.assertNotIn('test', path)
            response.read.assert_called_once_with(history.LIMIT + 1)
            response.status = 302
            self.assertEqual(history._read('http://radarr.invalid', 'test'), [])
            self.assertEqual(connection.call_count, 2)
            connection.reset_mock()
            for url in ('file:///dev/null', 'http://user:pass@example.invalid', 'http://radarr.invalid?key=private'):
                self.assertEqual(history._read(url, 'test'), [])
            connection.assert_not_called()

    def test_missing_titles_only_and_cache_config_change(self):
        with tempfile.TemporaryDirectory() as root, patch.object(history, '_read', return_value=[IMPORT]) as get:
            conf = Path(root) / 'arrporter.conf'
            conf.write_text('test')
            credentials = Mock(return_value=('http://radarr.invalid', 'test'))
            cache = history.MovieHistory()
            cache.apply([dict(service='radarr', job=JOB, title='Vorhanden'),
                         dict(service='sonarr', job=JOB)], conf, credentials)
            credentials.assert_not_called()
            for _ in range(2):
                row = dict(service='radarr', job=JOB, legacyMovie=True, issue='xREL', status='error')
                cache.apply([row], conf, credentials)
                self.assertEqual(row, dict(service='radarr', job=JOB, title='Leuchtturm', year=2018,
                                           titleFromHistory=True, issue='xREL', status='error'))
            self.assertEqual(get.call_count, 1)
            conf.write_text('new settings')
            get.side_effect = TimeoutError('private')
            row = dict(service='radarr', job=JOB, legacyMovie=True, title='Unbekannt')
            cache.apply([row], conf, credentials)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(row['title'], 'Unbekannt')
            self.assertNotIn('private', json.dumps(row))

    def test_old_log_recovered_without_changing_files(self):
        with tempfile.TemporaryDirectory() as root, patch.object(ui, 'ROOT', Path(root).resolve()), \
                patch.object(ui, '_read_config') as config, patch.object(ui.ui_settings, 'ROOT', Path(root).resolve()), \
                patch.object(ui.ui_sources, 'read_sources', return_value={'items': []}), \
                patch.object(ui.ui_settings, 'read_settings', return_value={}):
            base = ui.ROOT / 'radarr'
            (base / '_logs').mkdir(parents=True)
            (ui.ROOT / 'arrporter.conf').write_bytes(b"RADARR_URL=http://radarr.invalid\nRADARR_API_KEY=private\n")
            config.return_value = (str(base), '')
            log = base / '_logs' / (JOB + '.log')
            log.write_text('SKIP: Gesperrter Tracker: private\n')
            before = log.stat().st_mtime_ns
            media = ui.ui_media.Media()
            with patch.object(media, '_cached', side_effect=[history._index([IMPORT], include_ids=True), None]):
                view = ui.overview(ui.ActivityWatch().watch, media)
            row, = view['activity']['jobs']
            self.assertEqual((row['title'], row['year'], row['status']), ('Leuchtturm', 2018, 'skipped'))
            self.assertNotIn('private', json.dumps(view))
            self.assertEqual(log.stat().st_mtime_ns, before)
            self.assertFalse((base / '_state').exists())

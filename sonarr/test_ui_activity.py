import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ui_activity as activity


JOB = 'a' * 64
NOW = '2026-03-10T11:40:00Z'


class ActivityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.bases = {service: self.root / service for service in ('sonarr', 'radarr')}
        for base in self.bases.values():
            for kind in ('_state', '_events', '_logs'):
                (base / kind).mkdir(parents=True)
        self.radarr = self.bases['radarr']
        self.sonarr = self.bases['sonarr']
        self.folder = self.sonarr / '_events' / JOB
        self.folder.mkdir()

    def save(self, destination, **fields):
        destination.write_text(json.dumps(fields), encoding='utf-8')

    def test_radarr_manifest_status_source_and_cleanup(self):
        self.save(self.radarr / '_state' / (JOB + '.json'), status='cleaned', job=JOB,
                  source='/private/secret', release='Example.Movie.2021.German.DL.1080p-G',
                  updatedAt=NOW, cleanupUpdatedAt='2026-03-10T13:02:00+01:00',
                  submittedAt='2026-03-10T11:39:59Z', files=[dict(size=400), dict(size=14)])
        (self.radarr / '_logs' / (JOB + '.log')).write_text(
            NOW + ' Quelle: usenet; Client-Typ: sabnzbd\n' + NOW + ' ERROR: later secret', encoding='utf-8')
        (self.radarr / '_logs' / 'cleanup.log').write_text(
            '2026-03-10 12:40:00,153 ' + NOW +
            ' Fertig: 1 eindeutig bestätigte Aufträge; 0 Fehler; Modus=--apply\n'
            '2026-03-10 12:40:00,155 Pack-Prüfung-Lauf fehlgeschlagen (Exit 1).', encoding='utf-8')
        result = activity.snapshot(self.bases)
        self.assertNotIn('secret', json.dumps(result))
        row, = result['jobs']
        self.assertEqual(row['updatedAt'], '2026-03-10T12:02:00Z')
        self.assertEqual(row['submittedAt'], '2026-03-10T11:39:59Z')
        self.assertEqual((row['service'], row['source'], row['status']), ('radarr', 'Usenet', 'cleaned'))
        self.assertEqual((row['client'], row['clientType']), ('', 'sabnzbd'))
        self.assertEqual((row['title'], row['files'], row['sizeBytes']), ('Example Movie', 2, 414))
        service = result['services']['radarr']
        self.assertEqual((service['latestAt'], service['cleanupAt'], service['cleanupStatus']),
                         (row['updatedAt'], NOW, 'ok'))

    def test_sonarr_uses_real_client_and_only_transit_files(self):
        self.save(self.folder / 'latest-event.json', sonarr_series_title='Beispiel',
                  sonarr_episodefile_seasonnumber='1', sonarr_download_client_type='Usenet Blackhole',
                  sonarr_series_path='/data/library/secret', sonarr_download_id='secret')
        root = self.sonarr / 'Example.S01-G'
        root.mkdir()
        (root / 'episode.mkv').write_bytes(b'video')
        (root / 'Subs').mkdir()
        (root / 'Subs' / 'text.srt').write_bytes(b'sub')
        self.save(self.folder / 'plan.json', release=root.name,
                  videos=[dict(relative='episode.mkv', imported='secret')],
                  extras=[dict(relative='Subs/text.srt', snapshot='secret')])
        self.save(self.sonarr / '_state' / (JOB + '.json'), application='sonarr', status='accepted_unverified',
                  transitKind='directory', transitName=root.name, path=str(root))
        result = activity.snapshot(self.bases)
        row, = result['jobs']
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual((row['title'], row['release'], row['season']), ('Beispiel', root.name, 1))
        self.assertEqual((row['files'], row['sizeBytes'], row['source'], row['status']),
                         (2, 8, 'Blackhole', 'transit'))
        self.assertEqual((row['client'], row['clientType']), ('', 'Usenet Blackhole'))
        self.save(self.folder / 'plan.json', videos=[dict(relative='../_logs/job.log')])
        self.assertIsNone(activity.snapshot(self.bases)['jobs'][0]['sizeBytes'])

    def test_recent_jobs_distinct_by_service_and_log_only_filter(self):
        log = self.radarr / '_logs' / (JOB + '.log')
        log.write_text(NOW + ' Quelle: torrent; Client-Typ: qbittorrent\n' +
                       NOW + ' SKIP: Gesperrter Tag: COMPLETE\n', encoding='utf-8')
        self.save(self.folder / 'grab.json', sonarr_series_title='Serie', sonarr_download_client_type='unlisted',
                  sonarr_download_client='Client #2')
        with patch.object(activity, 'MAX_JOBS', 1):
            result = activity.snapshot(self.bases)
        self.assertFalse(result['truncated'])
        rows = {r['service']: r for r in result['jobs']}
        self.assertEqual((rows['radarr']['status'], rows['radarr']['source']), ('blocked', 'Torrent'))
        self.assertEqual((rows['sonarr']['status'], rows['sonarr']['source']), ('pending', 'Unbekannt'))
        self.assertEqual((rows['sonarr']['client'], rows['sonarr']['clientType']), ('Client #2', 'unlisted'))
        self.assertIsNone(rows['radarr']['files'])

    def test_sonarr_hook_keeps_distinct_blackholes_of_same_type(self):
        import sonarr_uppollo as hook
        clients = {'FTP 1.2', 'OCH [B]'}
        env = dict(TRANSIT_BASE=str(self.sonarr), DRY_RUN='true', SONARR_PACK_RECOVERY='off',
                   SONARR_URL='https://example.invalid', UPPOLLO_URL='https://example.invalid',
                   API_KEY='secret', SONARR_API_KEY='secret', sonarr_eventtype='Download',
                   sonarr_series_id='14', sonarr_download_client_type='Usenet Blackhole')
        self.enterContext(patch.object(hook, 'LOG_PATH', None))
        if os.name != 'posix':
            self.enterContext(patch.object(hook, 'lock', contextlib.nullcontext))
        with patch.object(os, 'environ', env), patch('sys.argv', ['hook']), contextlib.redirect_stdout(io.StringIO()):
            for idx, client in enumerate(clients):
                env.update(sonarr_download_id=str(idx), sonarr_download_client=client)
                hook.main()
        stored = [json.loads(p.read_text(encoding='utf-8'))
                  for p in (self.sonarr / '_events').glob('*/latest-event.json')]
        self.assertEqual({row['sonarr_download_client'] for row in stored}, clients)
        jobs = activity.snapshot(self.bases)['jobs']
        self.assertEqual(len(jobs), 2)
        self.assertEqual({(r['client'], r['clientType'], r['source']) for r in jobs},
                         {(name, 'Usenet Blackhole', 'Blackhole') for name in clients})

    def test_radarr_client_name_only_from_matching_source_line(self):
        path = self.radarr / '_logs' / (JOB + '.log')
        head = NOW + ' Quelle: blackhole; Client-Typ: usenet blackhole\n'
        path.write_text(head + NOW + ' Client-Name: Büro & Gäste #2 (Ö)\n', encoding='utf-8')
        row, = activity.snapshot(self.bases)['jobs']
        self.assertEqual((row['source'], row['clientType'], row['client']),
                         ('Blackhole', 'usenet blackhole', 'Büro & Gäste #2 (Ö)'))
        path.write_text(head + 'Client-Name: First\nSTART: #2\n' + head +
                        'Some other line\nClient-Name: unrelated\n', encoding='utf-8')
        row, = activity.snapshot(self.bases)['jobs']
        self.assertEqual((row['clientType'], row['client']), ('usenet blackhole', ''))

    def test_reject_unsafe_client_fields_entirely(self):
        for raw in [None, [], 3, '  ', 'a' * 81, 'FTP\nfake', 'FTP\rname', 'FTP\tname',
                    'user:pass', 'user@host', 'https://example.invalid', 'my.host.example',
                    '192.168.10.1', '/data/secret', r'C:\private', 'SAB <script>', 'ABC\u202e',
                    'passWord Test', 'API_KEY-abcd', 'Bearer xyz', 'Token xyz', 'abc123' * 6]:
            with self.subTest(raw=raw):
                self.assertEqual(activity.client_text(raw), '')
        self.save(self.folder / 'latest-event.json', sonarr_download_client_type='https://secret',
                  sonarr_download_client='api-key secret')
        (self.radarr / '_logs' / (JOB + '.log')).write_text(
            'Quelle: blackhole; Client-Typ: usenet blackhole\nClient-Name: /private/secret\n', encoding='utf-8')
        result = activity.snapshot(self.bases)
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual({(row['clientType'], row['client']) for row in result['jobs']},
                         {('', ''), ('usenet blackhole', '')})

    def test_only_allowlisted_log_values_and_last_attempt(self):
        log = self.radarr / '_logs' / (JOB + '.log')
        log.write_text('Quelle: usenet; Client-Typ: sabnzbd\nSTART: Modus=true\n'
                       'Prüfung OK: Release=Beispiel.2020.720p-G; Video=/secret; Kategorie=null\n'
                       'DRY RUN OK: secret', encoding='utf-8')
        row, = activity.snapshot(self.bases)['jobs']
        self.assertNotIn('secret', json.dumps(row))
        self.assertEqual((row['status'], row['source'], row['title']), ('tested', 'Unbekannt', 'Beispiel'))
        log.write_text('ERROR: https://host/?API_KEY=secret\n', encoding='utf-8')
        self.save(self.folder / 'latest-event.json', sonarr_series_title='/private/secret',
                  sonarr_release_title='API_KEY=secret')
        result = activity.snapshot(self.bases)
        self.assertNotIn('secret', json.dumps(result))
        self.assertIn('error', {r['status'] for r in result['jobs']})

    def test_unavailable_corrupt_and_oversized_records(self):
        self.assertFalse(activity.snapshot({})['services']['radarr']['available'])
        self.assertFalse(activity.snapshot({'sonarr': self.root / 'missing'})['services']['sonarr']['available'])
        self.assertFalse((self.root / 'missing').exists())
        self.save(self.radarr / '_state' / (JOB + '.json'), release='a' * activity.MAX_RECORD)
        (self.folder / 'grab.json').write_bytes(b'{"truncated"')
        self.save(self.sonarr / '_state' / ('f' * 64 + '.json'), job=JOB, status='cleaned')
        result = activity.snapshot(self.bases)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['jobs'], [])

    def test_bounded_listing_latest_first_and_cleanup_error(self):
        for i in range(3):
            path = self.radarr / '_state' / (str(i) * 64 + '.json')
            self.save(path, status='skipped_duplicate')
            os.utime(path, (1700000000 + i, 1700000000 + i))
        (self.radarr / '_logs' / 'cleanup.log').write_text(
            NOW + ' Fertig: 1 bestätigte Upload-Abschlüsse; 1 Fehler; Modus=--apply\n'
            '2026-03-10 12:40:00,153 Cleanup-Lauf fehlgeschlagen (Exit 1).', encoding='utf-8')
        with patch.object(activity, 'MAX_JOBS', 2):
            result = activity.snapshot(self.bases)
        self.assertTrue(result['truncated'])
        self.assertEqual([j['job'][0] for j in result['jobs']], ['2', '1'])
        self.assertTrue(all(j['status'] == 'duplicate' for j in result['jobs']))
        self.assertEqual(result['services']['radarr']['cleanupStatus'], 'error')
        self.assertEqual(result['services']['radarr']['cleanupAt'], NOW)

    @unittest.skipUnless(os.name == 'posix', 'Unix symlinks')
    def test_no_follow_or_fifo(self):
        other = self.root / 'outside'
        other.mkdir()
        private = other / 'any.json'
        self.save(private, status='cleaned', release='Private')
        (self.radarr / '_state' / (JOB + '.json')).symlink_to(private)
        (self.folder / 'latest-event.json').symlink_to(private)
        os.mkfifo(self.folder / 'grab.json')
        self.assertEqual(activity.snapshot(self.bases)['jobs'], [])
        (self.root / 'redirect').symlink_to(self.sonarr, target_is_directory=True)
        self.assertFalse(activity.snapshot({'sonarr': self.root / 'redirect'})['services']['sonarr']['available'])


if __name__ == '__main__':
    unittest.main()

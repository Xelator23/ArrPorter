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
    def test_pending_blackhole_handoff_explained(self):
        error = 'ERROR: Blackhole: Offene Übergabe für dieselbe Videodatei.'
        label, detail = activity._job_reason('radarr', 'error', error, {})
        self.assertIn('offen', label)
        self.assertIn('Keine neue Übergabe', detail)
        self.assertNotIn('private', str(activity._job_reason('radarr', 'error', error + ' /private', {})))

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

    def radarr_state(self, path, *, job=JOB, **changes):
        release = 'Movie.2025.1080p-G'
        direct = path.suffix == '.mkv'
        video = path.name if direct else 'movie.mkv'
        state = dict(application='radarr', job=job, status='accepted_unverified', submittedAt=NOW,
                     release=release, transitFolder=release if direct else path.name,
                     transitKind='file' if direct else 'directory', transitVideoName=video, path=str(path),
                     files=[dict(relative=video, kind='video', source='/secret/library.mkv', size=999)])
        self.save(self.radarr / '_state' / (job + '.json'), **{**state, **changes})

    def assert_inventory(self, status, files=None, size=None):
        result = activity.snapshot(self.bases)
        row, = result['jobs']
        self.assertEqual((row['status'], row['files'], row['sizeBytes']), (status, files, size))
        public = json.dumps(result)
        self.assertNotIn('secret', public)
        self.assertNotIn(json.dumps(str(self.root))[1:-1], public)
        self.assertNotIn('path', row)

    def test_missing_and_empty_transit_ignores_stored_sizes(self):
        video = self.radarr / 'movie.mkv'
        folder = self.radarr / 'Movie.2025.1080p-G'
        for status in ('accepted_unverified', 'cleanup_started', 'duplicate_cleanup_started', 'dupe_cleanup_started'):
            with self.subTest(status=status):
                self.radarr_state(video, status=status)
                self.assert_inventory('absent')
                self.radarr_state(folder, status=status)
                self.assert_inventory('absent')
                self.assertFalse(folder.exists())
                folder.mkdir()
                self.assert_inventory('absent')
                folder.rmdir()
        self.assertFalse(video.exists())

    def test_sonarr_direct_file_follows_plan_and_disappearance(self):
        video = self.sonarr / 'Series.S01E02-snk.mkv'
        self.save(self.folder / 'plan.json', videos=[dict(relative=video.name, size=999)], extras=[])
        self.save(self.sonarr / '_state' / (JOB + '.json'), application='sonarr', status='accepted_unverified',
                  transitKind='file', transitName=video.name, transitFolder=video.stem, path=str(video))
        video.write_bytes(b'episode')
        self.assert_inventory('transit', 1, 7)
        video.unlink()
        self.assert_inventory('absent')
        self.assertFalse(video.exists())

    def test_radarr_counts_real_files_and_hardlinks_without_mutating_anything(self):
        original = self.root / 'secret.mkv'
        original.write_bytes(b'video')
        video = self.radarr / 'movie.mkv'
        os.link(original, video)
        self.radarr_state(video)
        self.assert_inventory('transit', 1, 5)
        folder = self.radarr / 'Movie.2025.1080p-G'
        (folder / 'Subs').mkdir(parents=True)
        video.rename(folder / video.name)
        (folder / 'Subs' / 'de.srt').write_bytes(b'text')
        self.radarr_state(folder, files=[dict(relative=video.name, kind='video', size=998),
                                         dict(relative='Subs/de.srt', kind='extra', size=997)])
        def contents():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.rglob('*') if p.is_file()}
        before = contents()
        self.assert_inventory('transit', 2, 9)
        self.assertEqual(contents(), before)
        self.assertTrue(original.samefile(folder / video.name))

    def test_unsafe_or_ambiguous_names_and_manifests_do_not_count(self):
        video = self.radarr / 'movie.mkv'
        video.write_bytes(b'video')
        for changes in (dict(transitKind='unknown'), dict(transitVideoName='other.mkv'),
                        dict(transitVideoName='../secret.mkv'), dict(transitVideoName=''),
                        dict(files=[]), dict(files='invalid'), dict(files=[None]),
                        dict(files=[dict(relative='other.mkv', size=17)]),
                        dict(files=[dict(relative=video.name, size=20)] * 2)):
            with self.subTest(changes=changes):
                self.radarr_state(video, **changes)
                self.assert_inventory('unverified')
        outside = self.root / video.name
        outside.write_bytes(b'secret')
        self.radarr_state(outside)
        self.assert_inventory('unverified')

    def test_stat_budget_exhaustion_cannot_reuse_manifest_totals(self):
        video = self.radarr / 'movie.mkv'
        video.write_bytes(b'video')
        self.radarr_state(video)
        with patch.object(activity, 'MAX_STATS', 0):
            self.assert_inventory('unverified')

    def test_validate_directory_manifest_even_when_folder_is_missing(self):
        folder = self.radarr / 'Movie'
        self.radarr_state(folder, files=[dict(relative='../secret.mkv')])
        self.assert_inventory('unverified')
        self.radarr_state(folder, files=[dict(relative='movie.mkv')] * 2)
        self.assert_inventory('unverified')
        self.radarr_state(folder, status='superseded')
        self.assert_inventory('superseded')

    def test_unreadable_transit_file_is_not_absent(self):
        video = self.radarr / 'movie.mkv'
        video.write_bytes(b'video')
        self.radarr_state(video)
        check = os.access
        with patch.object(activity.os, 'access', side_effect=lambda p, m: p != video and check(p, m)):
            self.assert_inventory('unverified')

    def test_partial_cleanup_only_counts_remaining_files_in_manifest(self):
        folder = self.radarr / 'Movie'
        folder.mkdir()
        (folder / 'movie.mkv').write_bytes(b'actual video')
        (folder / 'other.txt').write_bytes(b'unrelated')
        self.radarr_state(folder, files=[dict(relative='movie.mkv'), dict(relative='Subs/text.srt')])
        self.assert_inventory('transit', 1, 12)
        self.assertTrue(activity.snapshot(self.bases)['jobs'][0]['partial'])
        (folder / 'movie.mkv').unlink()
        self.assert_inventory('absent')

    def test_distinct_paths_with_same_release_stay_separate(self):
        for i, folder in enumerate(('Movie', 'Movie2')):
            path = self.radarr / folder
            path.mkdir()
            (path / 'movie.mkv').write_bytes(b'x')
            self.radarr_state(path, job=str(i) * 64)
        rows = activity.snapshot(self.bases)['jobs']
        self.assertEqual([r['status'] for r in rows], ['transit', 'transit'])

    def test_legacy_folder_and_reserved_metadata(self):
        folder = self.radarr / 'Movie'
        folder.mkdir()
        (folder / 'movie.mkv').write_bytes(b'video')
        record = self.radarr / '_state' / (JOB + '.json')
        self.save(record, path=str(folder), files=[dict(relative='movie.mkv')], status='accepted_unverified')
        self.assert_inventory('transit', 1, 5)
        self.save(record, path=str(record.parent), files=[dict(relative=record.name)], status='accepted_unverified')
        self.assert_inventory('unverified')

    @unittest.skipUnless(os.name == 'posix', 'Unix symlinks')
    def test_redirected_transit_and_nested_extras_do_not_count(self):
        outside = self.root / 'secret.mkv'
        outside.write_bytes(b'video')
        video = self.radarr / 'movie.mkv'
        video.symlink_to(outside)
        self.radarr_state(video)
        self.assert_inventory('unverified')
        root = self.radarr / 'Movie.2025.1080p-G'
        root.mkdir()
        (root / video.name).write_bytes(b'video')
        (root / 'Subs').symlink_to(self.root, target_is_directory=True)
        self.radarr_state(root, files=[dict(relative=video.name, size=22),
                                       dict(relative='Subs/secret.mkv', size=22)])
        self.assert_inventory('unverified')
        self.assertTrue((root / 'Subs').is_symlink())

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'Unix permissions as non-root')
    def test_unreadable_directory_does_not_count_as_absent(self):
        root = self.radarr / 'Movie.2025.1080p-G'
        root.mkdir()
        (root / 'movie.mkv').write_bytes(b'video')
        self.radarr_state(root)
        root.chmod(0)
        try:
            self.assert_inventory('unverified')
        finally:
            root.chmod(0o700)

    def test_latest_submission_counts_once_with_older_state_updated_later(self):
        video = self.radarr / 'movie.mkv'
        video.write_bytes(b'video')
        newer = 'b' * 64
        history = 'c' * 64
        self.radarr_state(video, job=newer, submittedAt=NOW, updatedAt=NOW)
        self.radarr_state(video, submittedAt='2026-03-10T10:00:00Z', updatedAt='2026-03-10T14:00:00Z')
        self.radarr_state(video, job=history, status='cleaned', submittedAt='2026-03-10T15:00:00Z')
        rows = {r['job']: (r['status'], r['files'], r['sizeBytes']) for r in activity.snapshot(self.bases)['jobs']}
        self.assertEqual(rows, {JOB: ('superseded', None, None), newer: ('transit', 1, 5),
                                history: ('cleaned', 1, 999)})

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

    def test_skipped_sonarr_episode_has_number_without_plan(self):
        self.save(self.folder / 'latest-event.json', sonarr_eventtype='Download',
                  sonarr_episodefile_seasonnumber='03', sonarr_episodefile_episodenumbers='011',
                  sonarr_episodefile_episodeids='8924', sonarr_release_releasetype='SingleEpisode',
                  sonarr_release_title='Serie.S03E59.German', sonarr_series_title='Serie')
        (self.sonarr / '_logs' / (JOB + '.log')).write_text('SKIP: Test\n', encoding='utf-8')
        row, = activity.snapshot(self.bases)['jobs']
        self.assertEqual((row['status'], row['season'], row['episodeNumbers']), ('skipped', 3, [11]))
        self.assertEqual(row['releaseType'], 'SingleEpisode')
        self.assertNotIn('8924', json.dumps(row))

    def test_sonarr_release_kind_survives_without_episode_number(self):
        for kind in ('SingleEpisode', 'SeasonPack', 'MultiEpisode', 'secret'):
            with self.subTest(kind=kind):
                self.save(self.folder / 'latest-event.json', sonarr_release_releasetype=kind,
                          sonarr_release_seasonnumber='03', sonarr_episodefile_episodeids='157')
                row, = activity.snapshot(self.bases)['jobs']
                self.assertEqual(row['season'], 3)
                self.assertEqual(row['releaseType'], None if kind == 'secret' else kind)
                self.assertNotIn('episodeNumbers', row)

    def test_sonarr_pack_overrides_one_file_even_in_recovery(self):
        self.save(self.folder / 'latest-event.json', sonarr_episodefile_seasonnumber='3',
                  sonarr_episodefile_episodenumbers='11')
        for filename in ('recovery-plan.json', 'plan.json'):
            with self.subTest(filename=filename):
                self.save(self.folder / filename, releaseType='SeasonPack', videos=[dict(relative='a.mkv')])
                row, = activity.snapshot(self.bases)['jobs']
                self.assertEqual((row['season'], row['releaseType']), (3, 'SeasonPack'))
                self.assertNotIn('episodeNumbers', row)

    def test_sonarr_pack_grab_must_belong_to_download_even_with_known_client(self):
        fields = dict(sonarr_series_id='19', sonarr_download_id='abc',
                      sonarr_download_client_type='sabnzbd', sonarr_download_client='SABnzbd')
        self.save(self.folder / 'latest-event.json', sonarr_eventtype='Download',
                  sonarr_episodefile_seasonnumber='3', sonarr_episodefile_episodenumbers='11', **fields)
        for change in ({}, {'sonarr_series_id': '20'}, {'sonarr_download_id': 'other'},
                       {'sonarr_download_client': 'other'}, {'sonarr_release_seasonnumber': '4'}):
            with self.subTest(change=change):
                self.save(self.folder / 'grab.json', sonarr_eventtype='Grab',
                          sonarr_release_releasetype='SeasonPack', **{**fields, **change})
                row, = activity.snapshot(self.bases)['jobs']
                self.assertEqual(row['releaseType'], None if change else 'SeasonPack')
                self.assertEqual(row.get('episodeNumbers'), [11] if change else None)

    def test_sonarr_specials_multi_and_uncertain_records(self):
        self.save(self.folder / 'grab.json', sonarr_eventtype='Grab', sonarr_release_seasonnumber='0',
                  sonarr_release_releasetype='MultiEpisode', sonarr_release_episodenumbers='12,11|12')
        row, = activity.snapshot(self.bases)['jobs']
        self.assertEqual((row['season'], row['episodeNumbers']), (0, [11, 12]))
        self.assertEqual(row['releaseType'], 'MultiEpisode')
        for raw in ('', '1,/private/secret', '1,', '0', '8' * 300, ['secret']):
            with self.subTest(raw=raw):
                self.save(self.folder / 'latest-event.json', sonarr_episodefile_seasonnumber='2',
                          sonarr_episodefile_episodenumbers=raw, sonarr_episodefile_episodeids='83,84')
                row, = activity.snapshot(self.bases)['jobs']
                self.assertEqual(row['season'], 2)
                self.assertIsNone(row['releaseType'])
                self.assertNotIn('episodeNumbers', row)
                self.assertNotIn('secret', json.dumps(row))

    def test_sonarr_legacy_release_never_shows_partial_or_conflicting_episode(self):
        for name, season, expected in (('Show.S03E11.German', None, [11]), ('Show.S03.German', 3, None),
                                       ('Show.S04E11', 3, None), ('Show.S03E11-E12', 3, None),
                                       ('Show.S03E11-12', 3, None), ('Show.S03E11E12', 3, None)):
            with self.subTest(name=name):
                self.save(self.folder / 'latest-event.json', sonarr_episodefile_seasonnumber=season,
                          sonarr_release_title=name)
                row, = activity.snapshot(self.bases)['jobs']
                self.assertEqual((row['season'], row.get('episodeNumbers')), (3, expected))
                self.assertIsNone(row['releaseType'])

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
                  videos=[dict(relative='episode.mkv', imported='secret', size=50)],
                  extras=[dict(relative='Subs/text.srt', snapshot='secret', size=30)])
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
        self.assert_inventory('unverified')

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

    def movie_log(self, text):
        prefix = NOW + ' START: Modus=false (true=Test), Job=' + JOB + '\n'
        (self.radarr / '_logs' / (JOB + '.log')).write_text(prefix + text, encoding='utf-8')
        row, = activity.snapshot(self.bases)['jobs']
        return row

    def test_excluded_radarr_tracker_is_an_intentional_skip(self):
        row = self.movie_log(
            'Quelle: torrent; Client-Typ: qbittorrent\nClient-Name: qBittorrent\n'
            'Film-Metadaten: {"title":"Über den See: Wer?","year":2024,"release":"See.2024.1080p-G"}\n'
            'SKIP: Gesperrter Tracker: private.invalid/secret\n')
        self.assertEqual((row['title'], row['year'], row['release']), ('Über den See: Wer?', 2024, 'See.2024.1080p-G'))
        self.assertEqual((row['status'], row['issue']), ('skipped', 'Quelltracker ausgeschlossen'))
        self.assertIn('keine Übergabe', row['message'])
        self.assertNotIn('secret', json.dumps(row))
        self.assertNotIn('legacyMovie', row)
        self.assertFalse(list((self.radarr / '_state').iterdir()))
        tag = self.movie_log('SKIP: Gesperrter Tag: TEST\n')
        self.assertEqual((tag['status'], tag['issue']), ('blocked', 'Tag gesperrt'))

    def test_xrel_error_survives_trap_and_long_log(self):
        row = self.movie_log('Quelle: usenet; Client-Typ: sabnzbd\n'
                             'Film-Metadaten: {"title":"Sommer","year":"2020"}\n'
                             'Release-Name: Sommer.2020.720p-G\n' + 'Diagnose\n' * 3000 +
                             'xREL: HTTP 403 bei api.example.invalid. Wechsel zu example.invalid.\n'
                             'ERROR: xREL: Abruf fehlgeschlagen (HTTP 400). Keine Übergabe an upPollo.\n'
                             + NOW + ' ERROR: Abbruch in Zeile 245.\n')
        self.assertEqual((row['title'], row['year'], row['release']), ('Sommer', 2020, 'Sommer.2020.720p-G'))
        self.assertEqual((row['status'], row['issue']), ('error', 'xREL · HTTP 400'))
        self.assertNotIn('403', row['message'])
        self.assertNotIn('invalid', json.dumps(row))

    def test_ambiguous_nfo_in_release_root_survives_shell_trap(self):
        row = self.movie_log('Extras: 6 aktuelle Dateien übernommen.\n'
                             'ERROR: srrDB: Mehrdeutige NFO-Zuordnung unter ..\n'
                             + NOW + ' ERROR: Abbruch in Zeile 254.\n')
        self.assertEqual((row['status'], row['issue']), ('error', 'srrDB · NFO nicht eindeutig'))
        self.assertIn('Mehrere NFO-Dateien', row['message'])
        self.assertIn('Hauptordner des Releases', row['message'])
        self.assertIn('Keine Übergabe an upPollo.', row['message'])
        self.assertNotIn('..', row['message'])
        self.assertNotIn('Inhalt', row['message'])

    def test_radarr_nfo_comparison_shows_only_a_validated_pair(self):
        for identical, fragment in ((True, 'denselben Inhalt'), (False, 'unterschiedlichen Inhalt')):
            pair = dict(names=['movie-1080p.nfo', 'movie-1080p(1).nfo'], identical=identical)
            row = self.movie_log('ERROR: srrDB: Mehrdeutige NFO-Zuordnung unter Extras. Kandidaten: ' + json.dumps(pair))
            self.assertIn('Unterordner', row['message'])
            self.assertIn(fragment, row['message'])
            for name in pair['names']:
                self.assertIn(name, row['message'])

    def test_srrdb_known_causes_in_both_services(self):
        examples = (
            ('Unbekannter Block in der Subs-SRR (0x7a).', ['Untertitel', '0x7a']),
            ('Ungültige API-Antwort. Keine Übergabe an upPollo.', ['Ungültige API-Antwort']),
            ('NFO seit der Sicherung verändert.', ['seit der Sicherung verändert']),
            ('Unterschiedliche NFO-Inhalte mit derselben Referenz-CRC32.', ['Unterschiedliche NFO-Inhalte', 'CRC32']),
            ('NFO-Wiederherstellung unvollständig. Sicherung unter /private/path', ['wiederhergestellt', 'Sicherung']),
            ('Original-NFO ist nicht brauchbar.', ['nicht brauchbar']),
            ('Mehrdeutige CRC32-Zuordnung für Subs/film.sup (1234ABCD).', ['Subs/film.sup', 'Mehrdeutige']),
            ('Lokale Untertitelprüfung fehlgeschlagen: fehlender Partner Subs/film.sub.', ['IDX/SUB', 'Subs/film.sub']),
            ('Lokale Untertitelprüfung fehlgeschlagen: ungültiger IDX-Eintrag in Subs/film.idx.', ['IDX-Eintrag', 'film.idx']),
            ("Release-Name erwartet 'Film.1080p-G', geplant 'film.1080p-g'.", ['Kleinschreibung', 'Film.1080p-G', 'film.1080p-g']),
            ("Release-Ordner erwartet 'Film.1080p-G', geplant 'Film.G'; fehlt: Subs/film.idx; "
             "unerwarteter Name/Pfad: other.idx (lokal CRC32 1234ABCD). Keine Übergabe an upPollo.",
             ['Film.1080p-G', 'Film.G', 'Subs/film.idx', 'other.idx']),
            ('CRC32 weicht ab: film.mkv (srrDB ABCD0001, lokal ABCD0002). Keine Übergabe an upPollo.',
             ['film.mkv', 'ABCD0001', 'ABCD0002']),
            ('CRC32 der geladenen NFO weicht ab: film.nfo (srrDB ABCD0001, Download BBBB0002). Keine Übergabe an upPollo.',
             ['film.nfo', 'ABCD0001', 'BBBB0002']),
            ('Original-NFO film.nfo nicht abrufbar: srrDB: Abruf von https://private.invalid/token '
             'fehlgeschlagen (Versuch 1/2): HTTP Error 403: private.. Keine Übergabe an upPollo.', ['Original-NFO', 'HTTP 403']),
            ('Abruf von https://private.invalid/film.srr fehlgeschlagen (Versuch 2/2): <urlopen error timed out>.',
             ['Untertitel', 'zu lange']),
            ('Abruf von https://private.invalid/token fehlgeschlagen (Versuch 1/2): HTTP Error 302: Found.',
             ['Weiterleitung', 'HTTP 302']),
        )
        for service, base in self.bases.items():
            path = base / '_logs' / (JOB + '.log')
            for error, fragments in examples:
                with self.subTest(service=service, error=error):
                    path.write_text(f'{NOW} ERROR: srrDB: {error}\n', encoding='utf-8')
                    row, = activity.snapshot({service + '-demo': base})['jobs']
                    self.assertEqual(row['status'], 'error')
                    for part in fragments:
                        self.assertIn(part, row['message'])
                    self.assertNotIn('private', json.dumps(row))
                    self.assertEqual(row['message'].count('Keine Übergabe'), 1)

    def test_srrdb_limits_and_private_payloads(self):
        row = self.movie_log('ERROR: srrDB: ' + '; '.join(f'fehlt: file{n}.idx' for n in range(10))
                             + '. Keine Übergabe an upPollo.')
        self.assertIn('4 weitere Abweichungen', row['message'])
        self.assertNotIn('file6.idx', row['message'])
        for text in ('Abruf von https://private.invalid/key', 'fehlt: /private/test.mkv',
                     'fehlt: Subs/secret-token.idx', 'unerwarteter Name/Pfad: user@private.mkv',
                     'Mehrdeutige NFO-Zuordnung unter /private. Kandidaten: {"names":[null, 1],"identical":true}',
                     'Mehrdeutige NFO-Zuordnung unter .. Kandidaten: {"names":["private.nfo","b.nfo"],"identical":true}',
                     'Mehrdeutige NFO-Zuordnung unter .. Kandidaten: private',
                     "Release-Ordner erwartet 'test', geplant '/private/path'", 'unbekannt private'):
            with self.subTest(text=text):
                row = self.movie_log('ERROR: srrDB: ' + text)
                self.assertNotIn('private', json.dumps(row))
                self.assertNotIn('secret', json.dumps(row))
                self.assertNotIn('Details stehen im Protokoll', row['message'])

    def test_legacy_subtitle_diagnosis_reuses_only_release(self):
        row = self.movie_log('xREL: Release-Eintrag "Blaues.Licht.2022.German.1080p-G" gefunden; /private\n'
                             'ERROR: srrDB: Untertitel unter Subs angekündigt, Originalnamen nicht belegbar.\n'
                             'ERROR: Abbruch in Zeile 245.\n')
        self.assertEqual((row['title'], row['status']), ('Blaues Licht', 'error'))
        self.assertIn('Originalnamen', row['message'])
        self.assertNotIn('private', json.dumps(row))
        self.assertTrue(row['legacyMovie'])

    def test_subtitle_errors_and_successful_fallback_for_both_services(self):
        for service, base in self.bases.items():
            path = base / '_logs' / (JOB + '.log')
            for text, issue in (
                ('Untertitel unter /private angekündigt, lokal fehlen passende Untertitel.', 'srrDB · Untertitel fehlen'),
                ('Lokale Untertitelprüfung fehlgeschlagen: /private/test.idx.', 'Untertitel lokal nicht prüfbar'),
            ):
                with self.subTest(service=service, issue=issue):
                    path.write_text(f'{NOW} ERROR: srrDB: {text}\nERROR: Abbruch in Zeile 245.\n', encoding='utf-8')
                    row, = activity.snapshot({service: base})['jobs']
                    self.assertEqual((row['status'], row['issue']), ('error', issue))
                    self.assertNotIn('private', json.dumps(row))
            path.write_text('srrDB WARNUNG: Untertitel nur lokal geprüft. Originalnamen und CRC32 sind '
                            'nicht vollständig durch srrDB bestätigt.\nDRY RUN OK: Test\n', encoding='utf-8')
            row, = activity.snapshot({service: base})['jobs']
            self.assertEqual(row['status'], 'tested')
            self.assertNotIn('issue', row)

    def test_movie_identity_and_reason_stay_in_current_attempt(self):
        row = self.movie_log('Film-Metadaten: {"title":"Alt","year":2020}\n'
                             'ERROR: xREL: Abruf fehlgeschlagen (HTTP 400).\n'
                             'START: Modus=false (true=Test), Job=' + JOB + '\n'
                             'Film-Metadaten: {"title":"Neu","year":2021}\nDRY RUN OK: done\n')
        self.assertEqual((row['title'], row['status']), ('Neu', 'tested'))
        self.assertNotIn('message', row)
        self.save(self.radarr / '_state' / (JOB + '.json'), status='cleaned', job=JOB)
        row = self.movie_log('SKIP: Gesperrter Tracker: test\n')
        self.assertEqual(row['status'], 'cleaned')
        self.assertNotIn('issue', row)

    def test_unsafe_labels_and_unknown_errors_never_leak(self):
        for label in ('{"title":"https://private.invalid","release":"/private/path"}',
                      '{"title":"API_KEY=private","year":2000}', '{"title":"private\\nERROR: injection"}',
                      '{"title":[],"release":{"secret":"private"}}', '[]', 'invalid'):
            row = self.movie_log('Film-Metadaten: ' + label + '\nRelease-Name: /private\n'
                                 'ERROR: https://private.invalid/?key=private\n')
            self.assertNotIn('private', json.dumps(row))
            self.assertIn(JOB[:12], row['title'])
            self.assertNotIn('year', row)
        row = self.movie_log('START: Modus=false (true=Test), Job=' + 'b' * 64 +
                             '\nFilm-Metadaten: {"title":"Fremder Film"}\n')
        self.assertNotIn('Fremder Film', json.dumps(row))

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

    def test_legacy_repeated_radarr_job_recovers_type_only_for_same_job(self):
        path = self.radarr / '_logs' / (JOB + '.log')
        start = 'START: Modus=false (true=Test), Job=' + JOB + '\n'
        first = start + 'Quelle: usenet; Client-Typ: sabnzbd\n'
        skip = 'SKIP: Vorgang bereits angelegt. Vor erneutem Upload Status prüfen: /secret'
        for last, expected in [(start + skip, 'sabnzbd'), (start + 'SKIP: Gesperrt', ''),
                               (start.replace(JOB, 'z' * 64) + skip, '')]:
            path.write_text(first + last, encoding='utf-8')
            row, = activity.snapshot(self.bases)['jobs']
            self.assertEqual(row['clientType'], expected)
            self.assertEqual(row['client'], '')

    def test_sonarr_uses_grab_name_only_for_matching_download_series_and_type(self):
        event = dict(sonarr_series_id='112', sonarr_download_id='abc',
                     sonarr_download_client_type='Usenet Blackhole')
        self.save(self.folder / 'latest-event.json', sonarr_eventtype='Download', **event)
        for changes in ({}, {'sonarr_series_id': '113'}, {'sonarr_download_id': 'other'},
                        {'sonarr_download_client_type': 'SABnzbd'}):
            self.save(self.folder / 'grab.json', sonarr_eventtype='Grab', sonarr_download_client='FTP',
                      **{**event, **changes})
            row, = activity.snapshot(self.bases)['jobs']
            self.assertEqual(row['client'], '' if changes else 'FTP')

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

import contextlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cleanup_duplicates as d


START = '2026-09-11T10:50:48.100+02:00'
FINISH = '2026-09-11T10:50:51.010+02:00'
PATH = '/data/.uppollo_transit/sonarr/Example.S01E12.1080p-GROUP'
BEFORE = d.seconds('2026-09-11T11:00:00+02:00')


def line(message, when=FINISH):
    return f'time={when} level=INFO msg={json.dumps(message, ensure_ascii=False)}\n'


def dupe_lines():
    return [line('New Upload: ' + PATH, START),
            line('TMDb: Failed to fetch data for season 0'),
            line('found dupe: Example (exact size match 123=123)'),
            line(d.DUPE_SKIP), line('Cleaning Up!'), line(d.TERMINAL_ERROR)]


def state_for_path(path=PATH):
    return {'path': path, 'submittedAt': '2026-09-11T08:50:48Z',
            'updatedAt': '2026-09-11T08:50:48Z', 'status': 'accepted_unverified'}


class LogTests(unittest.TestCase):
    def test_explicit_dupe_and_terminal_failure_are_required(self):
        attempts = d.parse_attempts(dupe_lines())
        self.assertEqual(d.match_attempt(state_for_path(), attempts, BEFORE),
                         {'path': PATH, 'start': START, 'finish': FINISH})
        for sequence in (
            [line('New Upload: ' + PATH, START), line(d.TERMINAL_ERROR)],
            [line('New Upload: ' + PATH, START), line('found dupe: x'), line(d.TERMINAL_ERROR)],
            [line('New Upload: ' + PATH, START), line(d.DUPE_SKIP), line(d.TERMINAL_ERROR)],
            dupe_lines()[:-1], dupe_lines()[1:],
            dupe_lines()[:-1] + [line('Error during upload processing: timeout')],
            dupe_lines()[:-1] + [line(d.TERMINAL_SUCCESS)],
        ):
            with self.subTest(sequence=sequence):
                self.assertIsNone(d.match_attempt(state_for_path(), d.parse_attempts(sequence), BEFORE))

    def test_other_tracker_skip_is_not_treated_as_dupe_only(self):
        for message in ('OtherTracker: skipped · connection failed', 'Other Tracker: pending',
                        'Other Tracker: uploaded', 'RocketHD: skipped · filter failed'):
            logs = dupe_lines()[:-1] + [line(message), line(d.TERMINAL_ERROR)]
            self.assertIsNone(d.match_attempt(state_for_path(), d.parse_attempts(logs), BEFORE))

    def test_overlapping_jobs_are_rejected_and_later_job_can_recover(self):
        overlap = [line('New Upload: /other', START)] + dupe_lines() + [line(d.TERMINAL_ERROR)]
        self.assertIsNone(d.match_attempt(state_for_path(), d.parse_attempts(overlap), BEFORE))
        later = [entry.replace(PATH, '/another').replace('10:50:', '10:51:') for entry in dupe_lines()]
        attempts = d.parse_attempts(overlap + later)
        state = state_for_path('/another')
        state.update(submittedAt='2026-09-11T08:51:48Z', updatedAt='2026-09-11T08:51:48Z')
        self.assertIsNotNone(d.match_attempt(state, attempts, BEFORE))

    def test_later_start_for_same_path_blocks_even_without_a_finish(self):
        logs = dupe_lines() + [line('New Upload: ' + PATH, '2026-09-11T10:59:00+02:00')]
        self.assertIsNone(d.match_attempt(state_for_path(), d.parse_attempts(logs), BEFORE))

    def test_old_future_or_unordered_log_cannot_confirm_this_submission(self):
        attempts = d.parse_attempts(dupe_lines())
        state = dict(state_for_path(), submittedAt='2026-09-11T08:51:00Z')
        self.assertIsNone(d.match_attempt(state, attempts, BEFORE))
        self.assertIsNone(d.match_attempt(state_for_path(), attempts, d.seconds(FINISH)))
        unordered = dupe_lines()[:-1] + [line('Preparing', '2026-09-11T10:40:00+02:00'), line(d.TERMINAL_ERROR)]
        self.assertIsNone(d.match_attempt(state_for_path(), d.parse_attempts(unordered), BEFORE))

    def test_midnight_log_rotation_and_previous_unrelated_success(self):
        logs = [line(d.TERMINAL_SUCCESS)] + dupe_lines()
        logs = [entry.replace(START, '2026-09-10T23:59:58+02:00').replace(FINISH, '2026-09-11T00:00:02+02:00') for entry in logs]
        state = dict(state_for_path(), submittedAt='2026-09-10T21:59:58Z', updatedAt='2026-09-10T21:59:58Z')
        self.assertIsNotNone(d.match_attempt(state, d.parse_attempts(logs), BEFORE))

    def test_torrent_referencing_transit_blocks_cleanup(self):
        dest = Path('/data/transit/release')
        for info in (
            [{'content_path': '/data/transit/release/a.mkv', 'save_path': '/data/transit'}],
            [{'content_path': '/other', 'save_path': '/data/transit/release'}],
            [{'content_path': '/data/transit', 'save_path': '/data'}],
            [{'content_path': '', 'save_path': ''}],
        ):
            with self.assertRaises(ValueError):
                d.no_torrent_uses(dest, info)
        d.no_torrent_uses(dest, [{'content_path': '/data/transit/release-other', 'save_path': '/data/transit'}])


class CleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base = self.root / 'transit'
        self.base.mkdir()
        self.job = 'a' * 64
        self.folder = 'Example.S01E12.1080p-GROUP'
        self.dest = self.base / self.folder
        self.dest.mkdir()
        (self.base / '_state').mkdir()
        self.spool = self.base / '_events' / self.job
        self.snapshots = self.spool / 'extras'
        self.snapshots.mkdir(parents=True)
        self.library = self.root / 'library'
        self.library.mkdir()
        self.video = self.library / 'Renamed Episode.mkv'
        self.video.write_bytes(b'video-content')
        self.snapshot = self.snapshots / 'nfo.extra'
        self.snapshot.write_bytes(b'original nfo')
        os.link(self.video, self.dest / 'original.mkv')
        os.link(self.snapshot, self.dest / 'original.nfo')
        self.state_path = self.base / '_state' / (self.job + '.json')
        state = dict(state_for_path(str(self.dest)), application='sonarr', release=self.folder,
                     transitFolder=self.folder, downloadId='download', source='/original/source')
        d.s.write_json(self.state_path, state)
        d.s.write_json(self.spool / 'plan.json', {
            'transitFolder': self.folder, 'release': self.folder, 'root': '/original/source',
            'videos': [{'relative': 'original.mkv', 'imported': str(self.video)}],
            'extras': [{'relative': 'original.nfo', 'snapshot': str(self.snapshot), 'sha256': d.digest(self.snapshot)}]})
        d.s.write_json(self.spool / 'latest-event.json', {
            'sonarr_download_id': 'download', 'sonarr_series_path': str(self.library),
            'sonarr_episodefile_paths': str(self.video)})
        self.attempts = d.parse_attempts(dupe_lines())
        self.attempts[0]['path'] = str(self.dest)
        self.config = {'TRANSIT_BASE': str(self.base)}
        self.other = self.base / '_state' / ('b' * 64 + '.json')
        d.s.write_json(self.other, {'path': 'other-release', 'status': 'accepted_unverified'})
        self.other_before = self.other.read_bytes()
        for mock in [patch.object(d.s, 'lock', lambda _: contextlib.nullcontext()),
                     patch.object(d, 'qbit_info', return_value=[])]:
            mock.start()
            self.addCleanup(mock.stop)

    def cleanup(self, apply=True):
        return d.cleanup_job(self.config, self.job, self.attempts, BEFORE, apply)

    def test_check_and_apply_preserve_library_snapshots_other_jobs_and_prevent_replay(self):
        library_nfo = self.library / 'original.nfo'
        os.link(self.snapshot, library_nfo)
        initial = self.state_path.read_bytes()
        self.cleanup(False)
        self.assertEqual(self.state_path.read_bytes(), initial)
        self.assertEqual(len(list(self.dest.iterdir())), 2)
        self.cleanup()
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.video.read_bytes(), b'video-content')
        self.assertEqual(self.snapshot.read_bytes(), b'original nfo')
        self.assertTrue(library_nfo.samefile(self.snapshot))
        self.assertEqual(self.other.read_bytes(), self.other_before)
        state = d.read_json(self.state_path)
        self.assertEqual(state['status'], 'skipped_duplicate')
        self.assertEqual(state['duplicateEvidence']['start'], START)
        self.dest.mkdir()
        (self.dest / 'new-import.mkv').write_bytes(b'new')
        self.assertFalse(self.cleanup())
        self.assertTrue((self.dest / 'new-import.mkv').exists())

    def test_missing_or_replaced_library_file_keeps_entire_transit(self):
        self.video.unlink()
        with self.assertRaises(OSError):
            self.cleanup()
        self.video.write_bytes(b'other-content')
        with self.assertRaisesRegex(ValueError, 'stimmt nicht'):
            self.cleanup()
        self.assertEqual(len(list(self.dest.iterdir())), 2)
        self.assertEqual(d.read_json(self.state_path)['status'], 'accepted_unverified')

    def test_corrupt_snapshot_is_rejected_even_when_transit_shares_same_inode(self):
        self.snapshot.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Hash'):
            self.cleanup()
        self.assertTrue(self.dest.is_dir())

    def test_unplanned_file_or_missing_planned_file_preserves_all_remaining_data(self):
        extra = self.dest / 'unexpected.nfo'
        extra.write_bytes(b'extra')
        with self.assertRaisesRegex(ValueError, 'ungeplante'):
            self.cleanup()
        extra.unlink()
        (self.dest / 'original.nfo').unlink()
        with self.assertRaisesRegex(ValueError, 'fehlende'):
            self.cleanup()
        self.assertTrue((self.dest / 'original.mkv').exists())

    def test_another_open_job_on_same_folder_blocks(self):
        d.s.write_json(self.other, {'path': str(self.dest), 'status': 'accepted_unverified'})
        with self.assertRaisesRegex(ValueError, 'weiterer offener Auftrag'):
            self.cleanup()
        self.assertTrue(self.dest.is_dir())

    def test_qbit_error_and_failed_second_check_do_not_delete(self):
        with patch.object(d, 'qbit_info', side_effect=OSError('connection error')):
            with self.assertRaises(OSError):
                self.cleanup()
        with patch.object(d, 'qbit_info', side_effect=[[], OSError('second check')]):
            with self.assertRaises(OSError):
                self.cleanup()
        self.assertEqual(len(list(self.dest.iterdir())), 2)
        self.cleanup()
        self.assertEqual(d.read_json(self.state_path)['status'], 'skipped_duplicate')

    def test_interrupted_deletion_can_resume_using_original_acceptance_time(self):
        original = Path.unlink

        def fail_nfo(path, *args, **kwargs):
            if path == self.dest / 'original.nfo':
                raise OSError('simulated interruption')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'unlink', fail_nfo):
            with self.assertRaises(OSError):
                self.cleanup()
        self.assertFalse((self.dest / 'original.mkv').exists())
        self.assertTrue((self.dest / 'original.nfo').exists())
        state = d.read_json(self.state_path)
        self.assertEqual(state['status'], 'dupe_cleanup_started')
        self.assertEqual(state['dupeAcceptedAt'], '2026-09-11T08:50:48Z')
        self.cleanup()
        self.assertFalse(self.dest.exists())

    def test_unsafe_plan_relative_and_external_snapshot_are_rejected(self):
        path = self.spool / 'plan.json'
        plan = d.read_json(path)
        plan['videos'][0]['relative'] = '../outside.mkv'
        d.s.write_json(path, plan)
        with self.assertRaises(ValueError):
            self.cleanup()
        plan['videos'][0]['relative'] = 'original.mkv'
        plan['extras'][0]['snapshot'] = str(self.video)
        d.s.write_json(path, plan)
        with self.assertRaisesRegex(ValueError, 'außerhalb'):
            self.cleanup()
        self.assertEqual(len(list(self.dest.iterdir())), 2)


class StructuredLogTests(unittest.TestCase):
    """Anonymized fixtures from v1.22.0 events.go/process.go, not user logs."""
    path = '/transit/Example.S01-GROUP'
    release = 'Example.S01-GROUP'
    upload_id = '1234abcd'

    def record(self, message, second, **fields):
        return dict(time=f'2026-12-09T10:00:{second:02d}Z', level='INFO', msg=message,
                    upload_id=self.upload_id, endpoint='/api/upload', **fields)

    def records(self):
        return [self.record('New Upload: ' + self.path, 0),
                self.record('upload started', 1, release=self.release, path=self.path,
                            version='v1.22.0', trackers='[RocketHD]'),
                self.record('tracker result', 2, release=self.release, tracker='RocketHD',
                            outcome='skipped', dupe='true', added_to_client='false', reason='dupe found'),
                self.record('upload finished', 3, release=self.release, duration_ms='3000', outcome='skipped')]

    def lines(self, records):
        # slog quotes values containing whitespace, brackets or quotation marks.
        return [' '.join(key + '=' + json.dumps(value, ensure_ascii=False)
                         for key, value in record.items()) + '\n' for record in records]

    def check_records(self, records):
        return self.confirmed(self.lines(records))

    def test_v122_pure_dupe_and_background_messages(self):
        records = self.records()
        records.extend([self.record('Screenshot upload complete', 4),
                        dict(self.record('CrowdNFO background task', 5), upload_id='deadbeef')])
        self.assertTrue(self.check_records(records))
        # Attribute order cannot downgrade structured records to legacy proof.
        ordered = [dict(sorted(record.items(), key=lambda item: item[0] == 'msg')) for record in records]
        self.assertTrue(self.check_records(ordered))
        bare = self.lines(self.records())
        for value in ('time', 'level', 'upload_id', 'endpoint', 'outcome', 'dupe', 'added_to_client'):
            import re
            bare = [re.sub(r'\b' + value + r'="([^"\s]+)"', value + r'=\1', line) for line in bare]
        self.assertTrue(self.confirmed(bare))

    def test_all_declared_trackers_must_report_exactly_once(self):
        records = self.records()
        records[1]['trackers'] = '[RocketHD OtherTracker]'
        self.assertFalse(self.check_records(records))
        other = dict(records[2], tracker='OtherTracker')
        records.insert(3, other)
        self.assertTrue(self.check_records(records))
        self.assertFalse(self.check_records(records[:3] + [records[2]] + records[3:]))
        self.assertFalse(self.check_records(self.records()[:2] + [other] + self.records()[3:]))

    def test_filters_errors_mixed_success_and_seeding_dupe_are_not_dupe_cleanup(self):
        for change in ({'outcome': 'uploaded'}, {'outcome': 'seeding_dupe'}, {'outcome': 'pending'},
                       {'outcome': 'failed'}, {'dupe': 'false'}, {'added_to_client': 'true'},
                       {'reason': 'filter blocked'}, {'error': 'tracker failed'}):
            with self.subTest(change=change):
                records = self.records()
                records[2].update(change)
                self.assertFalse(self.check_records(records))
        for outcome in ('success', 'failed', 'canceled', 'pending'):
            records = self.records()
            records[3]['outcome'] = outcome
            self.assertFalse(self.check_records(records))
        records = self.records()
        records[3]['error'] = 'all tracker uploads failed'
        self.assertFalse(self.check_records(records))
        records = self.records()
        records[1]['trackers'] = '[RocketHD OtherTracker]'
        records.insert(3, dict(records[2], tracker='OtherTracker', outcome='failed', reason='timeout'))
        self.assertFalse(self.check_records(records))

    def test_missing_lifecycle_and_inconsistent_metadata(self):
        for missing in range(4):
            records = self.records()
            del records[missing]
            self.assertFalse(self.check_records(records))
        for step, key, value in ((1, 'path', '/wrong'), (1, 'trackers', '[]'),
                                 (1, 'trackers', '[RocketHD RocketHD]'),
                                 (1, 'trackers', '[RocketHD  OtherTracker]'),
                                 (1, 'trackers', 'RocketHD'), (1, 'release', ''),
                                 (2, 'release', 'Other'), (3, 'release', 'Other')):
            records = self.records()
            records[step][key] = value
            self.assertFalse(self.check_records(records), (step, key, value))
        records = self.records()
        self.assertFalse(self.check_records(records[:2] + [records[1]] + records[2:]))

    def test_identity_required_and_unknown_ids_cannot_finish_another_upload(self):
        for step in range(4):
            for key, value in (('upload_id', 'deadbeef'), ('upload_id', '1234abcd0'),
                               ('upload_id', 'zzzzzzzz'), ('endpoint', '/api/other')):
                records = self.records()
                records[step][key] = value
                self.assertFalse(self.check_records(records), (step, key, value))
            for key in ('upload_id', 'endpoint'):
                records = self.records()
                del records[step][key]
                self.assertFalse(self.check_records(records), (step, key))
        # Unknown unrelated terminal arriving inside an attempt cannot certify it.
        records = self.records()
        records.insert(3, dict(records[3], upload_id='deadbeef'))
        self.assertFalse(self.check_records(records))

    def test_duplicate_fields_invalid_quotes_and_truncated_records(self):
        for broken in (' upload_id=1234abcd', ' outcome=skipped', ' reason="bad\\q"',
                       ' broken="unterminated', ' detail="value"junk'):
            lines = self.lines(self.records())
            lines[2] = lines[2].rstrip('\n') + broken + '\n'
            self.assertFalse(self.confirmed(lines), broken)
        lines = self.lines(self.records())
        lines.insert(2, 'truncated\n')
        self.assertFalse(self.confirmed(lines))
        # Do not accept duplicate fields hidden before the final msg attribute.
        records = self.records()
        lines = self.lines([dict(sorted(record.items(), key=lambda item: item[0] == 'msg')) for record in records])
        lines[2] = 'upload_id=1234abcd ' + lines[2]
        self.assertFalse(self.confirmed(lines))

    def test_reused_id_repeated_terminal_and_reused_path_block_cleanup(self):
        records = self.records()
        self.assertFalse(self.check_records(records + [records[-1]]))
        self.assertFalse(self.check_records([records[-1]] + records))
        self.assertFalse(self.check_records(records + [self.record('New Upload: /another', 4)]))
        again = dict(self.record('New Upload: ' + self.path, 4), upload_id='deadbeef')
        self.assertFalse(self.check_records(records + [again]))
        records = self.records()
        records.insert(2, dict(self.record('New Upload: /another', 1), upload_id='deadbeef'))
        self.assertFalse(self.check_records(records))

    def test_unordered_timestamps_and_late_starts_fail_closed(self):
        records = self.records()
        records[2]['time'] = '2026-12-09T09:59:59Z'
        self.assertFalse(self.check_records(records))
        records = self.records()
        for record in records:
            record['time'] = record['time'].replace('10:00:0', '10:00:1')
        self.assertFalse(self.check_records(records))
        records = self.records()
        records[1]['time'] = '2026-12-09T10:00:01'
        self.assertFalse(self.check_records(records))

    def test_corrupt_later_start_revokes_completed_legacy_proof(self):
        legacy = [dict(time=f'2026-12-09T10:00:{second:02d}Z', level='INFO', msg=message)
                  for second, message in enumerate(('New Upload: ' + self.path, 'found dupe: Example',
                      'RocketHD: skipped · dupe found', 'Error during upload processing: all tracker uploads failed'))]
        # Legacy requires bare time/level with quoted msg.
        lines = [f'time={row["time"]} level=INFO msg={json.dumps(row["msg"], ensure_ascii=False)}\n' for row in legacy]
        self.assertTrue(self.confirmed(lines))
        broken = self.lines([self.record('New Upload: ' + self.path, 4)])[0].rstrip('\n')
        self.assertFalse(self.confirmed(lines + [broken + ' upload_id=deadbeef\n']))
        self.assertFalse(self.confirmed(lines + [broken.replace('2026-12-09T10:00:04Z', 'invalid-time') + '\n']))

    def test_legacy_evidence_cannot_complete_structured_attempt(self):
        records = self.records()[:2]
        for message in ('found dupe: Example', 'RocketHD: skipped · dupe found',
                        'Error during upload processing: all tracker uploads failed'):
            records.append(dict(time='2026-12-09T10:00:03Z', level='INFO', msg=message))
        self.assertFalse(self.check_records(records))

    def confirmed(self, lines):
        state = dict(path=self.path, submittedAt='2026-12-09T10:00:00Z', updatedAt='2026-12-09T10:00:00Z')
        return d.match_attempt(state, d.parse_attempts(lines), d.seconds('2026-12-09T10:01:00Z')) is not None


if __name__ == '__main__':
    unittest.main()

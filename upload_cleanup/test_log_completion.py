from pathlib import Path
import json
import shutil
import subprocess
import unittest


AWK = shutil.which('awk')
ROOT = Path(__file__).resolve().parent
PATH_A = '/data/arrporter-transit/Release-A'
PATH_B = '/data/arrporter-transit/Release-B'


def timestamp(second):
    return f'2026-12-01T12:00:{second:02d}.000Z'


def line(second, message):
    return f'time={timestamp(second)} level=INFO msg="{message}"'


def start(second, path=PATH_A):
    return line(second, 'New Upload: ' + path)


def queued(second, torrent='123', tracker='RocketHD'):
    return line(second, f'Screenshots for torrent {torrent} on {tracker} follow in the background, the result goes to the log')


def added(second, torrent='123', tracker='RocketHD'):
    return line(second, f'Screenshots added to torrent {torrent} on {tracker}')


def success(second):
    return line(second, 'Upload processed successfully')


def completion(begin, finish, path=PATH_A):
    return f'{timestamp(begin)}\t{timestamp(finish)}\t{path}'


def structured(second, message, ident='3a79370f', extra='', before=''):
    fields = f' upload_id={ident}' if ident is not None else ''
    return (f'time={timestamp(second)} level=PROGRESS {before}'
            f'msg={json.dumps(message)}{fields} endpoint=/api/upload{extra}')


def finished(second, ident='3a79370f', outcome='success'):
    return structured(second, 'upload finished', ident,
                      f' release=Example.Release duration_ms=4272 outcome={outcome}')


@unittest.skipUnless(AWK, 'The cleanup log parser requires awk')
class LogCompletionTests(unittest.TestCase):
    def assert_completions(self, lines, expected):
        # Feed both shipping parsers identical LF input, including a final newline.
        for app in ('radarr', 'sonarr'):
            with self.subTest(application=app):
                result = subprocess.run(
                    [AWK, '-f', str(ROOT / app / 'uppollo-completions.awk')],
                    input=('\n'.join(lines) + '\n').encode('utf-8'),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8'))
                self.assertCountEqual(result.stdout.decode('utf-8').splitlines(), expected)

    def test_legacy_without_background_tickets(self):
        self.assert_completions([start(0), success(1)], [completion(0, 1)])
        self.assert_completions([success(1)], [])
        self.assert_completions([start(0)], [])
        self.assert_completions([
            start(0), line(1, 'Error during upload processing: failed'),
            start(2, PATH_B), success(3),
        ], [completion(2, 3, PATH_B)])

    def test_core_success_waits_for_matching_screenshot_confirmation(self):
        self.assert_completions([start(0), queued(1), success(2)], [])
        self.assert_completions([start(0), queued(1), success(2), added(3)], [completion(0, 3)])

    def test_confirmation_before_core_success_uses_core_timestamp(self):
        self.assert_completions([start(0), queued(1), added(2)], [])
        self.assert_completions([start(0), queued(1), added(2), success(3)], [completion(0, 3)])

    def test_each_tracker_ticket_must_be_confirmed(self):
        pending = [start(0), queued(1), queued(2, '456', 'OtherTracker'), success(3), added(4)]
        self.assert_completions(pending, [])
        self.assert_completions(pending + [added(5), added(6, '456', 'OtherTracker')], [completion(0, 6)])

    def test_foreign_id_tracker_and_generic_upload_success_do_not_confirm(self):
        for unrelated in (
            added(3, '999'),
            added(3, '123', 'OtherTracker'),
            line(3, 'Screenshots uploaded successfully'),
            line(3, 'Screenshots uploaded successfully for torrent 123 on RocketHD'),
        ):
            with self.subTest(unrelated=unrelated):
                pending = [start(0), queued(1), success(2), unrelated]
                self.assert_completions(pending, [])
                self.assert_completions(pending + [added(4)], [completion(0, 4)])

    def test_background_jobs_can_complete_during_later_core_upload(self):
        self.assert_completions([
            start(0), queued(1), success(2),
            start(3, PATH_B), queued(4, '456'), added(5), success(6), added(7, '456'),
        ], [completion(0, 5), completion(3, 7, PATH_B)])

    def test_identical_numeric_ids_on_different_trackers_are_distinct(self):
        self.assert_completions([
            start(0), queued(1), queued(2, '123', 'OtherTracker'), success(3),
            added(4, '123', 'OtherTracker'), added(5),
        ], [completion(0, 5)])

    def test_tracker_names_with_spaces_and_punctuation_match_literally(self):
        for tracker in ('The Archive [EU]', 'Example+(HD)'):
            with self.subTest(tracker=tracker):
                pending = [start(0), queued(1, '123', tracker), success(2), added(3, '123', 'OtherTracker')]
                self.assert_completions(pending, [])
                self.assert_completions(pending + [added(4, '123', tracker)], [completion(0, 4)])

    def test_official_background_marker_without_id_blocks_completion(self):
        marker = line(1, 'Screenshots for the torrent on RocketHD follow in the background, the result goes to the log')
        self.assert_completions([start(0), marker, success(2), added(3)], [])

    def test_overlapping_core_uploads_remain_ambiguous(self):
        self.assert_completions([
            start(0), queued(1), start(2, PATH_B), queued(3, '456'),
            success(4), success(5), added(6), added(7, '456'),
        ], [])

    def test_reused_ticket_in_a_later_job_blocks_both_jobs(self):
        self.assert_completions([
            start(0), queued(1), added(2), success(3),
            start(4, PATH_B), queued(5), success(6), added(7),
        ], [])

    def test_failed_core_upload_stays_blocked_after_screenshots_complete(self):
        self.assert_completions([
            start(0), queued(1), line(2, 'Error during upload processing: failed'), added(3),
            start(4, PATH_B), success(5),
        ], [completion(4, 5, PATH_B)])

    def test_malformed_background_marker_never_allows_legacy_completion(self):
        malformed = [
            queued(1, 'not-a-number'),
            queued(1, ''),
            queued(1, '123', ''),
            queued(1)[:-1],
            line(1, 'Screenshots for torrent 123 on RocketHD follow in the background'),
        ]
        for marker in malformed:
            with self.subTest(marker=marker):
                self.assert_completions([start(0), marker, success(2), added(3)], [])

    def test_repeated_confirmation_emits_one_completion(self):
        self.assert_completions([
            start(0), queued(1), success(2), added(3), added(4),
        ], [completion(0, 3)])

    def test_v122_structured_lifecycle_and_background_screenshots(self):
        # Sanitized format observed in upPollo v1.22.0: no legacy terminal line.
        lines = [structured(0, 'New Upload: ' + PATH_A),
                 structured(0, 'upload started', extra=f' path={PATH_A} version=v1.22.0 trackers=[RocketHD]'),
                 structured(0, 'Identified').replace('msg="Identified"', 'msg=Identified'),
                 structured(1, 'Screenshots for torrent 89419 on RocketHD follow in the background, the result goes to the log'),
                 structured(2, 'upPollo executed successfully!', extra=' status=success'),
                 finished(2),
                 structured(3, 'Screenshots uploaded successfully!', extra=' status=success')]
        self.assert_completions(lines, [])
        self.assert_completions(lines + [structured(4, 'Screenshots added to torrent 89419 on RocketHD', extra=' status=success')], [completion(0, 4)])

    def test_v122_four_consecutive_uploads_with_fields_after_message(self):
        lines, expected = [], []
        for i, ident in enumerate(('3a79370f', '7113ce3c', '5d35d8df', '6d5ca713')):
            second = i * 10
            path = f'/data/transit/Example-{i}'
            ticket = f'torrent {89419+i} on RocketHD'
            lines.extend([structured(second, 'New Upload: ' + path, ident),
                          structured(second+1, f'Screenshots for {ticket} follow in the background, the result goes to the log', ident),
                          finished(second+2, ident),
                          structured(second+3, f'Screenshots added to {ticket}', ident, ' status=success')])
            expected.append(completion(second, second+3, path))
        self.assert_completions(lines, expected)

    def test_v122_interleaved_upload_ids_and_reversed_completions(self):
        a, b = '3a79370f', '7113ce3c'
        self.assert_completions([
            structured(0, 'New Upload: ' + PATH_A, a),
            structured(1, 'New Upload: ' + PATH_B, b),
            structured(2, 'Screenshots for torrent 123 on RocketHD follow in the background, the result goes to the log', a),
            structured(3, 'Screenshots for torrent 456 on RocketHD follow in the background, the result goes to the log', b),
            finished(4, b), finished(5, a),
            structured(6, 'Screenshots added to torrent 123 on RocketHD', a),
            structured(7, 'Screenshots added to torrent 456 on RocketHD', b),
        ], [completion(0, 6), completion(1, 7, PATH_B)])

    def test_v122_success_requires_same_id_and_success_outcome(self):
        for terminal in (finished(2, '7113ce3c'), finished(2, None),
                         finished(2, outcome='error'), finished(2, outcome='skipped'),
                         structured(2, 'upload finished'),
                         structured(2, 'upPollo executed successfully!', extra=' status=success'),
                         success(2)):
            with self.subTest(terminal=terminal):
                self.assert_completions([structured(0, 'New Upload: ' + PATH_A), terminal], [])

    def test_v122_screenshot_ack_requires_same_id_ticket_and_tracker(self):
        lines = [structured(0, 'New Upload: ' + PATH_A),
                 structured(1, 'Screenshots for torrent 123 on RocketHD follow in the background, the result goes to the log'),
                 finished(2)]
        for ack in (structured(3, 'Screenshots added to torrent 123 on RocketHD', '7113ce3c'),
                    structured(3, 'Screenshots added to torrent 999 on RocketHD'),
                    structured(3, 'Screenshots added to torrent 123 on OtherTracker'),
                    added(3)):
            self.assert_completions(lines + [ack], [])

    def test_v122_reused_id_or_conflicting_fields_never_confirm(self):
        self.assert_completions([structured(0, 'New Upload: ' + PATH_A), finished(1),
                                 structured(2, 'New Upload: ' + PATH_B), finished(3)], [])
        for start_line in (structured(0, 'New Upload: ' + PATH_A, extra=' upload_id=7113ce3c'),
                           structured(0, 'New Upload: ' + PATH_A, extra=' msg="different"'),
                           structured(0, 'New Upload: ' + PATH_A).replace('" upload_id=', ' upload_id=')):
            self.assert_completions([start_line, finished(2)], [])
        self.assert_completions([structured(0, 'New Upload: ' + PATH_A),
                                 finished(2) + ' outcome=error'], [])

    def test_v122_fields_before_msg_spaces_and_quoted_field_injection(self):
        path = '/data/transit/Release with spaces'
        self.assert_completions([
            structured(0, 'New Upload: ' + path, before='component=upload '),
            structured(1, 'A diagnostic says: upload_id=7113ce3c outcome=success'),
            finished(2),
        ], [completion(0, 2, path)])
        self.assert_completions([
            structured(0, 'New Upload: ' + path),
            structured(1, 'upload finished', extra=' note="outcome=success upload_id=7113ce3c"'),
        ], [])

    def test_v122_incomplete_legacy_upload_does_not_poison_identified_upload(self):
        self.assert_completions([start(0), structured(1, 'New Upload: ' + PATH_B),
                                 finished(2)], [completion(1, 2, PATH_B)])

    def test_v122_invalid_identity_and_foreign_endpoint_stay_pending(self):
        for ident in ('', 'not-an-id', 'a' * 32):
            self.assert_completions([structured(0, 'New Upload: ' + PATH_A, ident),
                                     finished(2, ident)], [])
        self.assert_completions([structured(0, 'New Upload: ' + PATH_A),
                                 finished(2).replace('endpoint=/api/upload', 'endpoint=/api/other')], [])
        self.assert_completions([structured(0, 'New Upload: ' + PATH_A),
                                 finished(2).replace(' endpoint=/api/upload', '')], [])

    def test_v122_escaped_path_does_not_produce_cleanup_evidence(self):
        for path in ('/data/transit/Quote"Name', '/data/transit/Back\\Slash', '/data/transit/Tab\tName'):
            self.assert_completions([structured(0, 'New Upload: ' + path), finished(2)], [])

    def test_v122_malformed_background_announcement_must_not_be_dropped(self):
        announcement = 'Screenshots for torrent 123 on RocketHD follow in the background, the result goes to the log'
        for marker in (structured(1, announcement) + ' upload_id=7113ce3c',
                       structured(1, announcement, None),
                       structured(1, announcement).replace('msg="Screenshots', 'msg=Screenshots'),
                       structured(1, announcement).replace('msg=', 'msg="diagnostic"\tmsg='),
                       structured(1, announcement).replace('" upload_id=', ' upload_id='),
                       structured(1, announcement.replace('123', 'unknown'))):
            self.assert_completions([
                structured(0, 'New Upload: ' + PATH_A), marker, finished(2),
                structured(3, 'Screenshots added to torrent 123 on RocketHD'),
            ], [])


if __name__ == '__main__':
    unittest.main()

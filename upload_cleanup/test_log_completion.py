from pathlib import Path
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


if __name__ == '__main__':
    unittest.main()

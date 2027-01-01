import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import zlib

from srrdb_check import check, fetch, subs_members


class FetchTests(unittest.TestCase):
    url = 'https://api.srrdb.com/v1/details/Movie-G'

    @patch('srrdb_check.time.sleep')
    @patch('srrdb_check.build_opener')
    def test_handshake_timeout_then_success(self, opener, sleep):
        request = opener.return_value.open
        request.side_effect = [URLError(TimeoutError('The handshake operation timed out')), io.BytesIO(b'ok')]
        self.assertEqual(fetch(self.url), b'ok')
        self.assertEqual([call.kwargs['timeout'] for call in request.call_args_list], [15, 30])
        sleep.assert_called_once_with(2)

    @patch('srrdb_check.time.sleep')
    @patch('srrdb_check.build_opener')
    def test_persistent_timeout_stops(self, opener, sleep):
        opener.return_value.open.side_effect = TimeoutError('timed out')
        with self.assertRaisesRegex(ValueError, 'Versuch 2/2'):
            fetch(self.url)
        self.assertEqual(opener.return_value.open.call_count, 2)
        sleep.assert_called_once_with(2)

    @patch('srrdb_check.time.sleep')
    @patch('srrdb_check.build_opener')
    def test_http_error_stops_immediately(self, opener, sleep):
        opener.return_value.open.side_effect = HTTPError(self.url, 404, 'Not found', {}, None)
        with self.assertRaisesRegex(ValueError, 'HTTP Error 404'):
            fetch(self.url)
        opener.return_value.open.assert_called_once()
        sleep.assert_not_called()

    @patch('srrdb_check.build_opener')
    def test_only_one_same_api_case_redirect(self, opener):
        request = opener.return_value.open
        path = '/v1/details/MOVIE-G'
        for location in ('', '/v1/details/Movie-G', '/v1/details/Other-G', '/v1/details/MOVIE-G/',
                         'https://other.invalid' + path, 'http://api.srrdb.com' + path,
                         '//api.srrdb.com' + path, 'https://api.srrdb.com@other.invalid' + path,
                         path + '?token=private', path + '#fragment', '/v1/details/%4DOVIE-G'):
            with self.subTest(location=location):
                request.reset_mock()
                request.side_effect = HTTPError(self.url, 302, 'Found', {'Location': location}, None)
                with self.assertRaisesRegex(ValueError, 'HTTP 302') as error:
                    check('Movie-G', 'Movie-G', {})
                self.assertNotIn('private', str(error.exception))
                request.assert_called_once()
        for response, message in ((HTTPError(self.url, 302, 'Found', {'Location': self.url}, None), 'HTTP 302'),
                                  (io.BytesIO(b'[]'), 'Unerwartete Antwort'),
                                  (io.BytesIO(b'{"name":"Movie-G"}'), 'Release-Name erwartet')):
            with self.subTest(message=message):
                request.reset_mock()
                request.side_effect = [HTTPError(self.url, 302, 'Found', {'Location': path}, None), response]
                with self.assertRaisesRegex(ValueError, message):
                    check('Movie-G', 'Movie-G', {})
                self.assertEqual(request.call_count, 2)

    @patch('srrdb_check.build_opener')
    def test_file_downloads_still_reject_redirects(self, opener):
        url = 'https://www.srrdb.com/download/file/Movie-G/movie.nfo'
        opener.return_value.open.side_effect = HTTPError(url, 302, 'Found', {'Location': self.url}, None)
        with self.assertRaisesRegex(ValueError, 'HTTP Error 302'):
            fetch(url)
        opener.return_value.open.assert_called_once()


def block(kind, payload=b'', flags=0):
    return struct.pack('<HBHH', kind * 257, kind, flags, 7 + len(payload)) + payload


def archive_member(name, crc=0x352441C2, flags=0x8000):
    raw = name.encode()
    header = struct.pack('<IIBIIBBHI', 3, 3, 2, crc, 0, 20, 48, len(raw), 32)
    return block(0x74, header + raw, flags)


def srr_volume(name, removed):
    return block(0x71, struct.pack('<H', len(name)) + name, int(removed))


def newsub(name, size, flags=0xC000):
    header = struct.pack('<IIBIIBBHI', size & 0xFFFFFFFF, 0, 2, 0, 0, 29, 48, len(name), 0)
    if flags & 0x0100:
        header += struct.pack('<II', size >> 32, 0)
    extra = b'Protect+' + struct.pack('<IQ', 1, 100) if name == b'RR' else b''
    return block(0x7A, header + name + extra, flags)


class CheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = Path(tmp.name) / 'library-name.mkv'
        source.write_bytes(b'abc')
        names = ('Subs/movie.idx', 'Subs/movie.sub', 'movie.nfo', 'movie.mkv')
        self.files = dict.fromkeys(names, source)
        stored = block(0x6a, struct.pack('<IH', 3, 4) + b'note', 0x8000) + b'abc'
        self.srr = block(0x69) + stored + archive_member('movie.idx') + archive_member('movie.sub')
        self.details = {'name': 'Movie-G', 'files': [
            {'name': 'movie.nfo', 'size': 3, 'crc': '352441c2'}, {'name': 'Sample/test.mkv', 'size': 1},
            {'name': 'Subs/movie.srr', 'size': len(self.srr), 'crc': f'{zlib.crc32(self.srr):08X}'}],
            'archived-files': [{'name': 'movie.mkv', 'size': 3, 'crc': '352441C2'}]}

    def read(self, url):
        if url == 'https://api.srrdb.com/v1/details/Movie-G':
            return json.dumps(self.details).encode()
        if url == 'https://www.srrdb.com/download/file/Movie-G/movie.nfo':
            return b'abc'
        self.assertEqual(url, 'https://www.srrdb.com/download/file/Movie-G/Subs/movie.srr')
        return self.srr

    def run_check(self, folder='Movie-G'):
        return check('Movie-G', folder, self.files, self.read)[0]

    def test_all_present(self):
        self.assertIn('4 Dateinamen', self.run_check())

    def test_canonical_case_for_srr_and_nfo_only_committed_after_verification(self):
        original = 'MOVIE-G'
        files = {k: v for k, v in self.files.items() if not k.endswith('.nfo')}
        plan = dict(release=original, transitFolder=original, root='/download/MOVIE-G')
        def read(url):
            if url.endswith('/details/' + original):
                target = 'https://api.srrdb.com/v1/details/Movie-G'
                raise HTTPError(url, 302, 'Found', {'Location': target}, None)
            return self.read(url)  # Asserts exact spelling in both /download/file URLs.
        self.details['files'][0]['crc'] = '00000000'
        with self.assertRaisesRegex(ValueError, 'CRC32 der geladenen NFO'):
            check(original, original, files, read, transit_plan=plan)
        self.assertEqual((plan['release'], plan['transitFolder']), (original, original))
        self.details['files'][0]['crc'] = '352441C2'
        report, replacements = check(original, original, files, read, transit_plan=plan)
        self.assertIn('Schreibweise für den Transitordner', report)
        self.assertEqual(replacements, {'movie.nfo': b'abc'})
        self.assertEqual(plan, dict(release='Movie-G', transitFolder='Movie-G', root='/download/MOVIE-G'))

    def test_folder_case_only_and_direct_file_without_folder(self):
        plan = {}
        check('Movie-G', 'movie-g', self.files, self.read, transit_plan=plan)
        self.assertEqual(plan, dict(release='Movie-G', transitFolder='Movie-G'))
        plan.clear()
        with self.assertRaisesRegex(ValueError, 'Release-Ordner erwartet'):
            check('Movie-G', 'Another-G', self.files, self.read, transit_plan=plan)
        self.assertFalse(plan)
        self.details['files'] = []
        video = {'movie.mkv': self.files['movie.mkv']}
        def read(url):
            return json.dumps(self.details).encode()
        check('movie-g', 'movie-g', video, read, transit_plan=plan, direct_candidate=True)
        self.assertFalse(plan)
        check('movie-g', 'movie-g', video, read, transit_plan=plan)
        self.assertEqual(plan, dict(release='Movie-G', transitFolder='Movie-G'))
        self.details['name'] = 'Different-G'
        with self.assertRaisesRegex(ValueError, 'Release-Name erwartet'):
            check('movie-g', 'movie-g', video, read, transit_plan={})

    def test_srr_uses_exact_download_url_and_canonical_transit_folder(self):
        self.details['files'][2]['name'] = 'SUBS/movie.srr'
        def read(url):
            if url.endswith('.srr'):
                self.assertEqual(url, 'https://www.srrdb.com/download/file/Movie-G/SUBS/movie.srr')
                return self.srr
            return self.read(url)
        plan = {}
        report, _ = check('Movie-G', 'Movie-G', self.files, read, mkv_plan=plan)
        self.assertIn('4 Dateinamen', report)
        self.assertEqual(plan, {})

    def test_duplicates_matching_reference_reuse_local_bytes_even_without_exact_name(self):
        for names in (('movie.nfo', 'movie(1).nfo'), ('old.NFO', 'copy.nfo', 'third.nfo')):
            with self.subTest(names=names):
                files = {path: src for path, src in self.files.items() if not path.endswith('.nfo')}
                files.update(dict.fromkeys(names, self.files['movie.nfo']))
                def no_nfo(url):
                    self.assertFalse(url.endswith('.nfo'), url)
                    return self.read(url)
                plan, duplicates = {}, {}
                report, payload = check('Movie-G', 'Movie-G', files, no_nfo,
                                        mkv_plan=plan, nfo_duplicates=duplicates)
                self.assertEqual(payload, {'movie.nfo': b'abc'})
                self.assertEqual(duplicates, {'movie.nfo': tuple(sorted(names))})
                self.assertEqual(plan, {})
                self.assertIn('kein Download erforderlich', report)
                self.assertNotIn('lokal fehlend', report)

    def test_nfo_selection_checks_every_file_and_prefers_a_matching_original_name(self):
        matching = self.files['movie.nfo']
        wrong = matching.with_name('wrong.nfo')
        wrong.write_bytes(b'wrong')
        def metadata_only(url):
            self.assertFalse(url.endswith('.nfo'), url)
            return self.read(url)
        for hits, selected in (({'movie.nfo'}, 'movie.nfo'),
                               ({'movie(1).nfo'}, 'movie(1).nfo'),
                               ({'movie.nfo', 'movie(1).nfo'}, 'movie.nfo'),
                               ({'movie(2).nfo', 'movie(1).nfo'}, 'movie(1).nfo')):
            with self.subTest(hits=hits):
                names = ('movie.nfo', 'movie(1).nfo', 'movie(2).nfo')
                files = {**self.files, **{name: matching if name in hits else wrong for name in names}}
                duplicates = {}
                report, payload = check('Movie-G', 'Movie-G', files, metadata_only,
                                        mkv_plan={}, nfo_duplicates=duplicates)
                self.assertEqual(payload, {'movie.nfo': b'abc'})
                self.assertEqual(duplicates, {'movie.nfo': tuple(sorted(names))})
                self.assertIn(f'{selected} -> movie.nfo', report)
                self.assertIn('3 lokale NFO-Dateien geprüft', report)
                self.assertNotIn('geladen und geprüft', report)

    def test_different_nfos_without_a_match_fetch_one_original(self):
        files = self.files.copy()
        for name, value in (('movie.nfo', b'first'), ('copy.nfo', b'second'), ('empty.nfo', b'')):
            path = files[name] = self.files['movie.nfo'].with_name(name)
            path.write_bytes(value)
        calls = []
        def response(url):
            if url.endswith('.nfo'):
                calls.append(url)
            return self.read(url)
        duplicates = {}
        report, payload = check('Movie-G', 'Movie-G', files, response, mkv_plan={}, nfo_duplicates=duplicates)
        self.assertEqual(payload, {'movie.nfo': b'abc'})
        self.assertEqual(calls, ['https://www.srrdb.com/download/file/Movie-G/movie.nfo'])
        self.assertIn('kein lokaler CRC32-Treffer', report)
        self.assertNotIn('lokal fehlend', report)
        self.assertEqual(duplicates, {'movie.nfo': ('copy.nfo', 'empty.nfo', 'movie.nfo')})

    def test_contradictory_matches_never_select_a_winner(self):
        other = self.files['movie.nfo'].with_name('other.nfo')
        other.write_bytes(b'different')
        self.files['other.nfo'] = other
        # Simulate two different byte sequences reported as equal by the checksum provider.
        original_crc = zlib.crc32
        def checksum(data, seed=0):
            return 0x352441C2 if data == b'different' else original_crc(data, seed)
        duplicates = {}
        with patch('srrdb_check.zlib.crc32', side_effect=checksum), self.assertRaisesRegex(
                ValueError, 'Unterschiedliche NFO-Inhalte'):
            check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan={}, nfo_duplicates=duplicates)
        self.assertEqual(duplicates, {})

    def test_duplicates_download_once_on_mismatch_and_preserve_original_bytes(self):
        source = self.files['movie.nfo'].with_name('copy.nfo')
        source.write_bytes(b'Original\r\n')
        self.files.update({'movie.nfo': source, 'movie(1).nfo': source})
        original = b'Original\n'
        self.details['files'][0]['crc'] = f'{zlib.crc32(original):08X}'
        calls = []
        def response(url):
            if url.endswith('.nfo'):
                calls.append(url)
                return original
            return self.read(url)
        duplicates = {}
        report, payload = check('Movie-G', 'Movie-G', self.files, response,
                                mkv_plan={}, nfo_duplicates=duplicates)
        self.assertEqual(calls, ['https://www.srrdb.com/download/file/Movie-G/movie.nfo'])
        self.assertIn('Original-NFO geladen und geprüft', report)
        self.assertEqual(payload, {'movie.nfo': original})
        self.assertEqual(source.read_bytes(), b'Original\r\n')

    def test_duplicates_never_publish_on_conflicts_or_bad_references(self):
        source = self.files['movie.nfo'].with_name('other.nfo')
        different = source.with_name('different.nfo')
        different.write_bytes(b'wrong local')
        for failure in ('folder', 'missing crc', 'timeout', 'bad crc', 'video', 'subtitles'):
            with self.subTest(failure=failure):
                source.write_bytes(b'changed')
                files = dict(self.files)
                files['other.nfo' if failure != 'folder' else 'Subs/other.nfo'] = source
                files['movie.nfo'] = different
                self.details['files'][0]['crc'] = None if failure == 'missing crc' else '352441c2'
                if failure == 'video':
                    files['movie.mkv'] = source
                elif failure == 'subtitles':
                    del files['Subs/movie.idx']
                def response(url):
                    if url.endswith('.nfo'):
                        self.assertIn(failure, ('timeout', 'bad crc'))
                        if failure == 'timeout':
                            raise OSError('timeout')
                        return b'wrong'
                    return self.read(url)
                plan, duplicates = {}, {}
                with self.assertRaises(ValueError):
                    check('Movie-G', 'Movie-G', files, response, mkv_plan=plan, nfo_duplicates=duplicates)
                self.assertEqual((plan, duplicates), ({}, {}))

    def test_multiple_references_and_no_reference_do_not_collapse_episode_nfos(self):
        self.files['second.nfo'] = self.files['movie.nfo']
        self.details['files'].append(dict(name='second.nfo', crc='352441C2'))
        for read in (self.read, lambda url: b'[]'):
            duplicates = {}
            _, payload = check('Movie-G', 'Movie-G', self.files, read, mkv_plan={}, nfo_duplicates=duplicates)
            self.assertEqual((payload, duplicates), ({}, {}))

    def test_loose_sample_is_not_required_or_a_crc_rename_candidate(self):
        self.details['files'] = [
            {'name': 'grp-title-1080p-sample.mkv', 'crc': '352441C2'},
            {'name': 'grp-title-1080p.nfo', 'crc': '352441C2'}]
        self.details['archived-files'] = [{'name': 'Title.1080p.mkv', 'crc': '352441C2'}]
        files = {'renamed.mkv': self.files['movie.mkv'], 'grp-title-1080p.nfo': self.files['movie.nfo']}
        plan = {}
        report, replacements = check('Movie-G', 'Movie-G', files, self.read, mkv_plan=plan)
        self.assertIn('2 Dateinamen', report)
        self.assertIn('grp-title-1080p-sample.mkv', report)
        self.assertEqual(plan, {'renamed.mkv': 'Title.1080p.mkv'})
        self.assertFalse(replacements)

    def test_sample_markers_in_both_lists_and_direct_mode(self):
        self.files = {'movie.mkv': self.files['movie.mkv']}
        self.details['files'] = [{'name': 'sample.MKV'}, {'name': 'film.Sample.mp4'},
                                 {'name': 'Samples/unmarked.mkv'}]
        self.details['archived-files'] += [{'name': 'film_SaMpLe.mkv'}, {'name': 'film sample.mkv'}]
        report, _ = check('Movie-G', None, self.files, self.read, direct_candidate=True)
        self.assertIn('1 Dateinamen', report)

    def test_sample_cannot_hide_missing_or_corrupt_main_video(self):
        self.details['files'].append({'name': 'movie-sample.mkv', 'crc': '00000000'})
        self.details['archived-files'][0]['crc'] = 'FFFFFFFF'
        with self.assertRaisesRegex(ValueError, 'CRC32 weicht ab: movie.mkv'):
            self.run_check()
        del self.files['movie.mkv']
        with self.assertRaisesRegex(ValueError, 'fehlt: movie.mkv'):
            self.run_check()
        self.details['archived-files'].clear()
        with self.assertRaisesRegex(ValueError, 'Keine prüfbare Videodatei'):
            self.run_check()

    def test_sample_substring_or_non_video_does_not_exempt_a_file(self):
        for name in ('Sample.Story.1080p.mkv', 'film-resample.mkv', 'film-sample.srt', 'Sampled.mp4'):
            with self.subTest(name=name):
                self.details['files'].append({'name': name, 'crc': '12345678'})
                with self.assertRaisesRegex(ValueError, 'fehlt: ' + name):
                    self.run_check()
                self.details['files'].pop()

    def test_srrdb_case_wins_after_crc_and_renames_matching_extras(self):
        self.files['Movie.mkv'] = self.files.pop('movie.mkv')
        plan = {'movie.mkv': 'Movie.mkv'}
        report, replacements = check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
        self.assertIn('Vorrang vor xREL', report)
        self.assertEqual(plan, {'movie.mkv': 'movie.mkv'})
        self.assertEqual(replacements, {})
        self.details['files'][0]['name'] = 'Movie.nfo'
        plan = {'movie.mkv': 'Movie.mkv'}
        _, replacements = check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
        self.assertEqual(plan, {'movie.mkv': 'movie.mkv', 'movie.nfo': 'Movie.nfo'})
        self.assertFalse(replacements)

    def test_bad_crc_or_missing_crc_never_commits_case_change(self):
        self.files['Movie.mkv'] = self.files.pop('movie.mkv')
        for crc in ('00000000', None):
            with self.subTest(crc=crc):
                plan = {'movie.mkv': 'Movie.mkv'}
                self.details['archived-files'][0]['crc'] = crc
                with self.assertRaisesRegex(ValueError, 'CRC32'):
                    check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
                self.assertEqual(plan, {'movie.mkv': 'Movie.mkv'})

    def test_case_resolution_rejects_ambiguous_names_and_path_changes(self):
        self.files['Movie.mkv'] = self.files.pop('movie.mkv')
        plan = {'movie.mkv': 'Movie.mkv'}
        self.details['archived-files'].append({'name': 'MOVIE.mkv', 'crc': '352441C2'})
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige'):
            check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
        self.details['archived-files'].pop()
        for other in ('Subs/movie.mkv', 'movie.mp4', '.hidden.mkv'):
            with self.subTest(other=other), self.assertRaises(ValueError):
                self.details['archived-files'][0]['name'] = other
                check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
        self.assertEqual(plan, {'movie.mkv': 'Movie.mkv'})

    def test_no_writable_plan_retains_exact_name_check(self):
        self.files['Movie.mkv'] = self.files.pop('movie.mkv')
        with self.assertRaisesRegex(ValueError, 'fehlt: movie.mkv'):
            self.run_check()

    def test_crc_renames_without_xrel_and_restores_only_verified_nfo(self):
        source = self.files['movie.mkv']
        other = source.with_name('wrong.nfo')
        other.write_bytes(b'changed')
        files = {path.replace('movie', 'Long Movie Name'): source for path in self.files}
        files['Long Movie Name.nfo'] = other
        plan = {}
        def broken(url):
            return b'bad' if url.endswith('.nfo') else self.read(url)
        with self.assertRaisesRegex(ValueError, 'CRC32 der geladenen NFO'):
            check('Movie-G', 'Movie-G', files, broken, mkv_plan=plan)
        self.assertEqual(plan, {})
        report, replacements = check('Movie-G', 'Movie-G', files, self.read, mkv_plan=plan)
        self.assertIn('Transitname laut CRC32', report)
        self.assertEqual(plan, {p: p.replace('Long Movie Name', 'movie') for p in files})
        self.assertEqual(replacements, {'movie.nfo': b'abc'})
        self.assertEqual(other.read_bytes(), b'changed')

    def test_direct_mkv_composes_xrel_and_crc_only_once(self):
        self.details['files'] = []
        files = {'Inner/Title.mkv': self.files['movie.mkv']}
        plan = {'Inner/title.mkv': 'Inner/Title.mkv'}
        with patch('srrdb_check.file_crc', return_value=0x352441C2) as digest:
            check('Movie-G', 'Other', files, self.read, direct_candidate=True, mkv_plan=plan)
            digest.assert_called_once_with(self.files['movie.mkv'])
        self.assertEqual(plan, {'Inner/title.mkv': 'Inner/movie.mkv'})

    def test_duplicate_crcs_on_either_side_do_not_resolve(self):
        self.files['different.mkv'] = self.files.pop('movie.mkv')
        for side in ('local', 'reference'):
            files = self.files.copy()
            if side == 'local':
                files['second.mkv'] = files['different.mkv']
            else:
                self.details['archived-files'].append({'name': 'second.mkv', 'crc': '352441C2'})
            plan = {}
            with self.subTest(side=side), self.assertRaisesRegex(ValueError, 'Mehrdeutige CRC32'):
                check('Movie-G', 'Movie-G', files, self.read, mkv_plan=plan)
            self.assertEqual(plan, {})

    def test_ambiguous_or_misplaced_nfo_stops_before_download(self):
        nfo = self.files.pop('movie.nfo').with_name('other.nfo')
        nfo.write_bytes(b'wrong')
        for paths in (['a.nfo', 'b.nfo'], ['Other/a.nfo'], ['a.nfo']):
            files = {**self.files, **dict.fromkeys(paths, nfo)}
            if paths == ['a.nfo']:
                self.details['files'].append({'name': 'second.nfo', 'crc': '12345678'})
            def no_download(url):
                self.assertFalse(url.endswith('.nfo'))
                return self.read(url)
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                check('Movie-G', 'Movie-G', files, no_download, mkv_plan={})

    def test_subs_srr_includes_ifo_and_sup_with_crc(self):
        source = self.files['movie.mkv']
        self.srr += archive_member('dvd.ifo') + archive_member('pgs.sup')
        self.details['files'][2].update(size=len(self.srr), crc=f'{zlib.crc32(self.srr):08X}')
        self.files.update({'Subs/old.IFO': source, 'Subs/old.SUP': source})
        plan = {}
        check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
        self.assertEqual(plan, {'Subs/old.IFO': 'Subs/dvd.ifo', 'Subs/old.SUP': 'Subs/pgs.sup'})
        bad = source.with_name('bad.sup')
        bad.write_bytes(b'bad')
        self.files['Subs/old.SUP'] = bad
        plan = {}
        with self.assertRaisesRegex(ValueError, 'fehlt: Subs/pgs.sup'):
            check('Movie-G', 'Movie-G', self.files, self.read, mkv_plan=plan)
        self.assertEqual(plan, {})

    def test_missing_and_wrong_case(self):
        self.files['Subs/MOVIE.idx'] = self.files.pop('Subs/movie.idx')
        del self.files['Subs/movie.sub']
        with self.assertRaises(ValueError) as caught:
            self.run_check()
        for message in ['fehlt: Subs/movie.idx', 'fehlt: Subs/movie.sub', 'unerwarteter Name/Pfad: Subs/MOVIE.idx']:
            self.assertIn(message, str(caught.exception))

    def test_directory_and_single_file(self):
        with self.assertRaisesRegex(ValueError, 'Release-Ordner erwartet'):
            self.run_check('movie-g')
        self.details['files'] = []
        self.files = {'movie.mkv': self.files['movie.mkv']}
        self.assertIn('1 Dateinamen', self.run_check(None))

    def test_crc_independent_of_reported_size(self):
        self.details['archived-files'][0]['size'] = 2
        self.assertIn('CRC32', self.run_check())
        self.details['files'][0]['crc'] = '00000000'
        with self.assertRaisesRegex(ValueError, r'movie\.nfo \(srrDB 00000000, Download 352441C2\)'):
            self.run_check()

    def test_changed_video_and_subtitles(self):
        source = self.files['movie.mkv']
        source.write_bytes(b'abd')
        with self.assertRaises(ValueError) as caught:
            self.run_check()
        for name in ('Subs/movie.idx', 'Subs/movie.sub', 'movie.mkv'):
            self.assertIn('CRC32 weicht ab: ' + name, str(caught.exception))

    def test_recover_only_wrong_nfo_with_exact_original_bytes(self):
        source = self.files['movie.nfo'].with_name('raw.nfo')
        source.write_bytes(b'abc\r\n')
        self.files['movie.nfo'] = source
        report, originals = check('Movie-G', 'Movie-G', self.files, self.read)
        self.assertEqual(originals, {'movie.nfo': b'abc'})
        self.assertIn('Original-NFO geladen und geprüft: movie.nfo', report)
        self.assertEqual(source.read_bytes(), b'abc\r\n')
        def unavailable(url):
            if url.endswith('movie.nfo'):
                raise OSError('404')
            return self.read(url)
        with self.assertRaisesRegex(ValueError, 'movie.nfo nicht abrufbar'):
            check('Movie-G', 'Movie-G', self.files, unavailable)

    def test_streamed_video(self):
        self.assertEqual(check('Movie-G', 'Movie-G', self.files, self.read)[1], {})
        data = bytes(range(256)) * 5000
        self.files['movie.mkv'].write_bytes(data)
        self.files = {'movie.mkv': self.files['movie.mkv']}
        self.details['files'] = []
        self.details['archived-files'][0]['crc'] = f'{zlib.crc32(data):08x}'
        self.assertIn('CRC32', self.run_check())

    def test_missing_nfo_and_missing_crc(self):
        del self.files['movie.nfo']
        report, originals = check('Movie-G', 'Movie-G', self.files, self.read)
        self.assertEqual(originals, {'movie.nfo': b'abc'})
        self.assertIn('lokal fehlend', report)
        del self.details['files'][0]['crc']
        with self.assertRaisesRegex(ValueError, 'CRC32-Referenz fehlt'):
            self.run_check()

    def test_restored_nfo_needs_matching_folder(self):
        del self.files['movie.nfo']
        with self.assertRaisesRegex(ValueError, 'Release-Ordner erwartet'):
            check('Movie-G', 'Wrong', self.files, self.read, direct_candidate=True)

    def test_missing_invalid_and_conflicting_reference(self):
        del self.details['files'][0]['crc']
        with self.assertRaisesRegex(ValueError, 'CRC32-Referenz fehlt: movie.nfo'):
            self.run_check()
        self.details['files'].append({'name': 'movie.mkv', 'crc': '00000000'})
        with self.assertRaisesRegex(ValueError, 'Widersprüchliche CRC32'):
            self.run_check()
        self.details['files'].pop()
        self.details['files'][2]['crc'] = 'bad'
        with self.assertRaisesRegex(ValueError, 'CRC32'):
            self.run_check()

    def test_stored_and_split_subtitle_crc(self):
        name = b'movie.idx'
        stored = block(0x6a, struct.pack('<IH', 3, len(name)) + name, 0x8000) + b'abc'
        first = archive_member('movie.sub', 0x12345678, 0x8002)
        final = archive_member('movie.sub', 0x352441C2, 0x8001)
        members = subs_members(block(0x69) + stored + first + final)
        self.assertEqual({str(p): crc for p, crc in members.items()},
                         {'movie.idx': 0x352441C2, 'movie.sub': 0x352441C2})
        self.assertEqual(list(subs_members(block(0x69) + first).values()), [None])

    def test_removed_recovery_after_two_vobsub_pairs(self):
        names = ('movie-forced.sub', 'movie.idx', 'movie.sub', 'movie-forced.idx')
        self.srr = (block(0x69) + srr_volume(b'movie.rar', True)
                    + b''.join(archive_member(name) for name in names)
                    + newsub(b'RR', 514) + block(0x7B))
        meta = self.details['files'][2]
        meta.update(size=len(self.srr), crc=f'{zlib.crc32(self.srr):08X}')
        for name in names:
            self.files['Subs/' + name] = self.files['movie.mkv']
        self.assertIn('6 Dateinamen', self.run_check())
        wrong = self.files['movie.mkv'].with_name('wrong.sub')
        wrong.write_bytes(b'wrong')
        self.files['Subs/movie-forced.sub'] = wrong
        with self.assertRaisesRegex(ValueError, 'CRC32 weicht ab: Subs/movie-forced.sub'):
            self.run_check()
        del self.files['Subs/movie-forced.sub']
        with self.assertRaisesRegex(ValueError, 'fehlt: Subs/movie-forced.sub'):
            self.run_check()
        meta['crc'] = '00000000'
        with self.assertRaisesRegex(ValueError, 'CRC32 der Metadaten'):
            self.run_check()

    def test_newsub_payloads_and_per_volume_recovery_flags(self):
        payload = archive_member('not-a-subtitle.sub')
        data = (block(0x69) + srr_volume(b'movie.rar', True)
                + archive_member('movie.idx') + newsub(b'RR', 514)
                + srr_volume(b'movie.r00', False)
                + newsub(b'RR', len(payload)) + payload
                + newsub(b'CMT', len(payload), flags=0) + payload
                + archive_member('movie.sub') + block(0x7B))
        self.assertEqual({str(path) for path in subs_members(data)}, {'movie.idx', 'movie.sub'})

    def test_newsub_invalid_headers_and_truncated_data_stop(self):
        for invalid in (block(0x7A), newsub(b'RR', 514), newsub(b'CMT', 3) + b'ab',
                        newsub(b'CMT', 1 << 32, flags=0x8100),
                        srr_volume(b'movie.rar', True) + newsub(b'RRX', 100),
                        block(0x7A, bytes(25)), block(0x7A, bytes(25), flags=0x0100),
                        block(0x71), block(0x71, b'\x05\x00x', flags=1),
                        srr_volume(b'movie.rar', True) + block(0x7B) + newsub(b'RR', 514),
                        block(0x7F)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                subs_members(self.srr + invalid)

    def test_unknown_release_and_errors(self):
        self.details = []
        self.assertIn('Kein Eintrag', self.run_check())
        self.details = {'error': 'service unavailable'}
        with self.assertRaises(ValueError):
            self.run_check()
        with self.assertRaises(ValueError):
            check('Movie-G', None, {}, lambda url: b'<html>')

    def test_unresolved_subs_and_malformed_headers(self):
        self.details['files'][2] = {'name': 'Subs/movie.sfv', 'size': 31}
        with self.assertRaisesRegex(ValueError, 'Lokale Untertitelprüfung fehlgeschlagen'):
            self.run_check()
        for invalid in [b'', self.srr[:-1], block(0x69) + archive_member('../sample.idx')]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                subs_members(invalid)

    def test_sfv_does_not_make_incomplete_subs_srr_optional(self):
        self.details['files'].append({'name': 'Subs/movie.sfv'})
        self.srr = block(0x69) + archive_member('movie.sub', flags=0x8002)
        self.details['files'][2]['crc'] = f'{zlib.crc32(self.srr):08X}'
        with self.assertRaisesRegex(ValueError, 'Unvollständige Archivfolge'):
            self.run_check()


class LocalSubtitleTests(unittest.TestCase):
    packet = (b'\0\0\1\xba' + bytes(10) + b'\0\0\1\xbd').ljust(2048, b'\0')
    index = (b'# VobSub index file, v7 (do not modify this line!)\r\nid: de, index: 0\r\n'
             b'timestamp: 00:00:01:000, filepos: 000000000\r\n'
             b'timestamp: 00:00:02:000, filepos: 000000800\r\n')
    text = b'1\n00:00:00,800 --> 00:00:01,900\nTest\n'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = {}
        self.store('movie.mkv', b'abc')
        self.entries = [{'name': 'Subs/movie-subs.sfv', 'crc': 'ABCD1234'}]
        self.video = {'name': 'movie.mkv', 'crc': '352441C2'}
        self.plan = {}

    def store(self, name, data):
        # Deliberately use opaque snapshot names as in Sonarr.
        source = self.root / str(len(self.files))
        source.write_bytes(data)
        self.files[name] = source

    def pair(self, base='Subs/movie'):
        self.store(base + '.idx', self.index)
        self.store(base + '.sub', self.packet * 2)

    def verify(self):
        def lookup(url):
            self.assertEqual(url, 'https://api.srrdb.com/v1/details/Film-G')
            return json.dumps({'name': 'Film-G', 'files': self.entries, 'archived-files': [self.video]}).encode()
        return check('Film-G', 'Film-G', self.files, lookup, mkv_plan=self.plan)[0]

    def test_local_pairs_and_forced_track_keep_names(self):
        self.pair()
        self.pair('Subs/movie-de-forced')
        self.entries.append({'name': 'Subs/movie-subs.rar', 'crc': '00000000'})
        report = self.verify()
        self.assertIn('Dateien mit bestätigter CRC32: 1. Nur lokal geprüfte Untertiteldateien: 4.', report)
        self.assertIn('srrDB WARNUNG: Untertitel nur lokal geprüft.', report)
        self.assertNotIn('srrDB OK:', report)
        self.assertFalse(self.plan)

    def test_generic_and_top_level_archive(self):
        self.pair()
        for marker in ('Subs/subs.sfv', 'movie-subs.rar'):
            self.entries = [{'name': marker}]
            self.assertIn('srrDB WARNUNG', self.verify())

    def test_sfv_folder_case_for_local_vobsub_pair(self):
        self.pair('Subs/group-movie_1080p_ger')
        for folder in ('SUBS', 'subs', 'SuBs', 'Subs'):
            self.entries = [{'name': f'{folder}/group-movie_1080p_subs.sfv'}]
            with self.subTest(folder=folder):
                self.assertIn('srrDB WARNUNG', self.verify())
                self.assertEqual(self.plan, {})
        del self.files['Subs/group-movie_1080p_ger.sub']
        with self.assertRaisesRegex(ValueError, 'fehlender Partner'):
            self.verify()
        self.assertFalse(self.plan)

    def test_subs_case_respects_explicit_crc_and_filename(self):
        self.entries = [{'name': 'SUBS/movie.srt', 'crc': '00000000'}]
        self.store('subs/old.srt', self.text)
        with self.assertRaisesRegex(ValueError, 'fehlt: Subs/movie.srt'):
            self.verify()
        self.assertFalse(self.plan)
        self.entries[0]['crc'] = f'{zlib.crc32(self.text):08X}'
        self.verify()
        self.assertEqual(self.plan, {'subs/old.srt': 'Subs/movie.srt'})

    def test_folder_case_does_not_change_language_or_file_case(self):
        self.store('SUBS/de/movie.srt', self.text)
        for name in ('subs/DE/movie.srt', 'subs/de/Movie.srt'):
            self.entries = [{'name': name}]
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'fehlt: Subs/'):
                self.verify()
            self.assertFalse(self.plan)
        self.entries = [{'name': 'subs/de/movie.srt'}]
        self.assertIn('srrDB WARNUNG', self.verify())
        self.assertEqual(self.plan, {'SUBS/de/movie.srt': 'Subs/de/movie.srt'})

    def test_no_merging_of_case_variants_or_episode_paths(self):
        self.entries = [{'name': 'SUBS/movie-subs.sfv'}]
        self.store('Subs/movie.idx', self.index)
        self.store('SUBS/movie.sub', self.packet * 2)
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige'):
            self.verify()
        self.files['Subs/movie.sub'] = self.files.pop('SUBS/movie.sub')
        self.entries.append({'name': 'Subs/movie-subs.rar'})
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige'):
            self.verify()
        self.entries = [{'name': 'E01/SUBS/movie-subs.sfv'}]
        with self.assertRaisesRegex(ValueError, 'Untertitel unter E01/Subs'):
            self.verify()
        self.assertFalse(self.plan)

    def test_episode_subtitles_cannot_satisfy_another_episode(self):
        self.entries = [{'name': 'E01/Subs/main-subs.sfv'}, {'name': 'E02/Subs/main-subs.sfv'}]
        self.video['name'] = 'E01/main.mkv'
        self.files['E01/main.mkv'] = self.files.pop('movie.mkv')
        self.entries.append({'name': 'E02/main.mkv', 'crc': '352441C2'})
        self.store('E02/main.mkv', b'abc')
        self.pair('E01/Subs/main')
        with self.assertRaisesRegex(ValueError, 'Untertitel unter E02/Subs'):
            self.verify()
        self.pair('E02/Subs/main')
        self.assertIn('srrDB WARNUNG', self.verify())

    def test_no_archive_marker_cannot_admit_arbitrary_track(self):
        self.entries = []
        self.pair()
        with self.assertRaisesRegex(ValueError, 'unerwarteter Name/Pfad'):
            self.verify()

    def test_listed_orphan_even_with_correct_crc(self):
        self.entries = [{'name': 'Subs/movie.idx', 'crc': f'{zlib.crc32(self.index):08X}'}]
        self.store('Subs/movie.idx', self.index)
        with self.assertRaisesRegex(ValueError, 'fehlender Partner'):
            self.verify()

    def test_empty_missing_foreign_or_misplaced(self):
        for path in ('Subs/other.srt', 'Subs/de/movie.srt', 'movie.srt', 'Subs/movie.ifo', None):
            with self.subTest(path=path):
                if path:
                    self.store(path, self.text)
                with self.assertRaisesRegex(ValueError, 'lokal fehlen passende Untertitel'):
                    self.verify()
                if path:
                    del self.files[path]

    def test_archive_cannot_hide_extra_subtitles_or_missing_episode(self):
        self.pair()
        self.entries.append({'name': 'Subs/other-subs.sfv'})
        with self.assertRaisesRegex(ValueError, 'lokal fehlen passende Untertitel'):
            self.verify()
        self.entries.pop()
        self.store('Subs/other.srt', self.text)
        with self.assertRaisesRegex(ValueError, 'unerwarteter Name/Pfad: Subs/other.srt'):
            self.verify()

    def test_sfv_does_not_override_an_explicit_list(self):
        self.pair()
        self.entries.append({'name': 'Subs/movie.srt', 'crc': '12345678'})
        with self.assertRaisesRegex(ValueError, 'fehlt: Subs/movie.srt'):
            self.verify()
        self.store('Subs/movie.srt', self.text)
        with self.assertRaisesRegex(ValueError, 'CRC32 weicht ab: Subs/movie.srt'):
            self.verify()

    def test_missing_partner_and_mixed_stems(self):
        self.store('Subs/movie.idx', self.index)
        with self.assertRaisesRegex(ValueError, 'fehlender Partner'):
            self.verify()
        self.store('Subs/movie-forced.sub', self.packet)
        with self.assertRaisesRegex(ValueError, 'fehlender Partner'):
            self.verify()
        del self.files['Subs/movie.idx']
        with self.assertRaisesRegex(ValueError, 'fehlender Partner'):
            self.verify()

    def test_every_offset_and_packet_checked_before_nfo_download_or_rename(self):
        self.pair()
        self.files['other.mkv'] = self.files.pop('movie.mkv')
        self.entries.append({'name': 'movie.nfo', 'crc': '352441C2'})
        for idx, sub in ((b'', self.packet), (self.index, b''), (self.index, self.packet),
                         (self.index, self.packet + bytes(2048)), (self.index, self.packet * 2 + b'X'),
                         (self.index.replace(b'800', b'801'), self.packet * 2),
                         (self.index.replace(b'800', b'XYZ'), self.packet * 2)):
            self.files['Subs/movie.idx'].write_bytes(idx)
            self.files['Subs/movie.sub'].write_bytes(sub)
            with self.subTest(length=len(sub)), self.assertRaisesRegex(ValueError, 'Lokale Untertitelprüfung'):
                self.verify()
            self.assertEqual(self.plan, {})

    def test_named_missing_crc_and_known_crc_on_other_half(self):
        self.pair()
        self.entries = [{'name': 'Subs/movie.idx'}, {'name': 'Subs/movie.sub', 'crc': '00000000'}]
        with self.assertRaisesRegex(ValueError, 'CRC32 weicht ab: Subs/movie.sub'):
            self.verify()
        self.entries[1]['crc'] = f'{zlib.crc32(self.packet * 2):08X}'
        self.assertIn('srrDB WARNUNG', self.verify())
        self.files['Subs/movie.idx'].write_bytes(self.index + b'timestamp: garbage')
        with self.assertRaisesRegex(ValueError, 'Lokale Untertitelprüfung'):
            self.verify()
        self.files['Subs/Movie.idx'] = self.files.pop('Subs/movie.idx')
        with self.assertRaisesRegex(ValueError, 'fehlt: Subs/movie.idx'):
            self.verify()

    def test_video_nfo_and_invalid_crc_remain_strict(self):
        self.pair()
        for crc in (None, '00000000', 'broken'):
            self.video['crc'] = crc
            with self.subTest(crc=crc), self.assertRaisesRegex(ValueError, 'CRC32'):
                self.verify()
        self.video['crc'] = '352441C2'
        self.entries.append({'name': 'movie.nfo'})
        with self.assertRaisesRegex(ValueError, 'CRC32-Referenz fehlt: movie.nfo'):
            self.verify()
        self.entries[1] = {'name': 'Subs/movie.idx', 'crc': 'broken'}
        with self.assertRaisesRegex(ValueError, 'Ungültige CRC32'):
            self.verify()

    def test_other_formats_and_incomplete_tracks(self):
        dialogue = b'[Events]\nDialogue: 0,0:00:02.30,0:00:03.30,Default,,0,0,0,,Test\n'
        pgs = b'PG' + bytes(8)
        for ext, content in [('srt', self.text), ('vtt', b'WEBVTT\n\n00:01.000 --> 00:02.000\nTest\n'),
                             ('ass', dialogue), ('ssa', dialogue),
                             ('sup', pgs + b'\x15\0\x01X' + pgs + b'\x80\0\0')]:
            with self.subTest(ext=ext):
                path = 'Subs/movie.' + ext
                self.store(path, content)
                self.assertIn('srrDB WARNUNG', self.verify())
                self.files[path].write_bytes(b'broken')
                with self.assertRaisesRegex(ValueError, 'Lokale Untertitelprüfung'):
                    self.verify()
                del self.files[path]

    def test_ifo_requires_a_real_track(self):
        self.store('Subs/movie.ifo', b'DVDVIDEO-VTS' + bytes(2048))
        with self.assertRaisesRegex(ValueError, 'lokal fehlen'):
            self.verify()
        self.pair()
        self.assertIn('srrDB WARNUNG', self.verify())
        self.files['Subs/movie.ifo'].write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, 'IFO'):
            self.verify()

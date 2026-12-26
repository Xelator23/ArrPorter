import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import xrel_check as x


def encoded(value):
    return json.dumps(value).encode('utf-8')


MISSING = {'error_type': 'api', 'error': 'id_not_found', 'error_description': 'No item found.'}


def http_error(status=404, body=None):
    return HTTPError('https://api.xrel.to/private?secret=hidden', status,
                     'secret=hidden', {}, io.BytesIO(encoded(MISSING) if body is None else body))


class FetchTests(unittest.TestCase):
    url = x.API_BASE + '/p2p/rls_info.json?dirname=Example-G'

    @patch('xrel_check.build_opener')
    def test_request_has_user_agent_and_redirects_are_disabled(self, build):
        build.return_value.open.return_value = io.BytesIO(b'{}')
        self.assertEqual(x.fetch(self.url), b'{}')
        self.assertIsInstance(build.call_args.args[0], x.NoRedirect)
        self.assertIsNone(build.call_args.args[0].redirect_request(None, None, None, None, None, None))
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, self.url)
        self.assertEqual(request.get_header('Accept'), 'application/json')
        self.assertIn('ArrPorter', request.get_header('User-agent'))
        self.assertEqual(build.return_value.open.call_args.kwargs['timeout'], 15)

    @patch('xrel_check.time.sleep')
    @patch('xrel_check.build_opener')
    def test_one_timeout_retry_then_success(self, build, sleep):
        build.return_value.open.side_effect = [URLError(TimeoutError('secret=hidden')), io.BytesIO(b'{}')]
        self.assertEqual(x.fetch(self.url), b'{}')
        self.assertEqual([call.kwargs['timeout'] for call in build.return_value.open.call_args_list], [15, 30])
        sleep.assert_called_once_with(2)

    @patch('xrel_check.time.sleep')
    @patch('xrel_check.build_opener')
    def test_persistent_timeout_and_other_network_errors_are_safe(self, build, sleep):
        for error, calls in ((TimeoutError('secret=hidden'), 2),
                             (URLError('secret=hidden'), 1), (OSError('secret=hidden'), 1)):
            with self.subTest(error=type(error).__name__):
                build.return_value.open.reset_mock()
                sleep.reset_mock()
                build.return_value.open.side_effect = error
                with self.assertRaises(ValueError) as caught:
                    x.fetch(self.url)
                self.assertNotIn('secret', str(caught.exception))
                self.assertEqual(build.return_value.open.call_count, calls)
                self.assertEqual(sleep.call_count, calls - 1)

    @patch('xrel_check.time.sleep')
    @patch('xrel_check.build_opener')
    def test_http_errors_do_not_retry(self, build, sleep):
        error = http_error(429)
        build.return_value.open.side_effect = error
        with self.assertRaises(HTTPError):
            x.fetch(self.url)
        build.return_value.open.assert_called_once()
        sleep.assert_not_called()
        error.close()

    @patch('xrel_check.build_opener')
    def test_response_is_read_with_a_hard_limit(self, build):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'x' * (x.LIMIT + 1)
        build.return_value.open.return_value = response
        with self.assertRaisesRegex(ValueError, 'Größenlimit'):
            x.fetch(self.url)
        response.read.assert_called_once_with(x.LIMIT + 1)


class LookupTests(unittest.TestCase):
    release = 'Example.2026.1080p-GROUP'

    def test_p2p_first_and_optional_metadata_ignored(self):
        read = Mock(return_value=encoded({'dirname': self.release, 'id': None,
                                         'flags': {'nuke_rls': True}, 'genre': 'irrelevant'}))
        self.assertEqual(x.lookup(self.release, read), self.release)
        read.assert_called_once_with(x.API_BASE + '/p2p/rls_info.json?dirname=' + self.release)

    def test_scene_fallback_only_for_explicit_missing_record(self):
        for missing in (encoded(MISSING), http_error()):
            read = Mock(side_effect=[missing, encoded({'dirname': self.release})])
            self.assertEqual(x.lookup(self.release, read), self.release)
            self.assertEqual([urlsplit(call.args[0]).path for call in read.call_args_list],
                             ['/v2/p2p/rls_info.json', '/v2/release/info.json'])

    def test_403_retries_identical_query_and_preserves_case_checks(self):
        release = 'Example + &Grüße.1080p-GROUP'
        denied = http_error(403, b'secret=hidden')
        read = Mock(side_effect=[denied, encoded({'dirname': release}), encoded({'dirname': release})])
        log = Mock()
        lower = release.lower()
        _, changes = x.check(lower, [lower + '.mkv'], read=read, log=log)
        self.assertEqual(changes, {lower + '.mkv': release + '.mkv'})
        self.assertTrue(denied.closed)
        log.assert_called_once()
        self.assertIn('HTTP 403', log.call_args.args[0])
        self.assertIn('api-alternate.xrel.top', log.call_args.args[0])
        self.assertNotIn('secret', log.call_args.args[0])
        self.assertEqual(x.lookup(lower, read), release)
        primary, alternate, next_lookup = [call.args[0] for call in read.call_args_list]
        self.assertEqual(alternate, primary.replace('https://api.xrel.to/', 'https://api-alternate.xrel.top/'))
        self.assertEqual(parse_qs(urlsplit(alternate).query), {'dirname': [lower]})
        self.assertEqual(next_lookup, primary)

    def test_403_on_either_endpoint_keeps_scene_on_alternate(self):
        for first, second, middle in ((http_error(403), http_error(), 'alternate-p2p'),
                                      (http_error(), http_error(403), 'primary-scene')):
            with self.subTest(middle=middle):
                read = Mock(side_effect=[first, second, encoded({'dirname': self.release})])
                self.assertEqual(x.lookup(self.release, read, log=Mock()), self.release)
                urls = [call.args[0].split('?')[0] for call in read.call_args_list]
                self.assertEqual(urls, [
                    x.API_BASE + '/p2p/rls_info.json',
                    (x.ALTERNATE_API_BASE + '/p2p/rls_info.json' if middle == 'alternate-p2p'
                     else x.API_BASE + '/release/info.json'),
                    x.ALTERNATE_API_BASE + '/release/info.json'])

    def test_alternate_errors_stop_and_do_not_leak_details(self):
        for result in (http_error(403), http_error(429), http_error(500), b'bad json secret=hidden',
                       URLError('secret=hidden'), encoded({'dirname': 'Other-GROUP'})):
            read = Mock(side_effect=[http_error(403), result])
            with self.assertRaises(ValueError) as caught:
                x.check(self.release, read=read, log=Mock())
            self.assertNotIn('secret', str(caught.exception))
            self.assertEqual(read.call_count, 2)

    def test_alternate_allows_only_explicit_misses_and_never_switches_back(self):
        for final in (403, 404):
            read = Mock(side_effect=[http_error(403), http_error(), http_error(final)])
            log = Mock()
            if final == 403:
                with self.assertRaisesRegex(ValueError, 'HTTP 403'):
                    x.lookup(self.release, read, log=log)
            else:
                self.assertIsNone(x.lookup(self.release, read, log=log))
            self.assertEqual(read.call_count, 3)
            log.assert_called_once()

    def test_both_missing_continue_with_clear_message(self):
        read = Mock(side_effect=[http_error(), http_error()])
        report, changes = x.check(self.release, [self.release + '.mkv'], read=read)
        self.assertIn('Kein Eintrag', report)
        self.assertIn('Weiter mit lokalen Prüfungen', report)
        self.assertEqual(changes, {})
        self.assertEqual(read.call_count, 2)

    def test_query_is_encoded_without_new_parameters(self):
        release = 'Example + &?/Grüße#-GROUP'
        read = Mock(return_value=encoded({'dirname': release}))
        self.assertEqual(x.lookup(release, read), release)
        parsed = urlsplit(read.call_args.args[0])
        self.assertEqual(parsed.netloc, 'api.xrel.to')
        self.assertEqual(parse_qs(parsed.query), {'dirname': [release]})
        self.assertEqual(parsed.fragment, '')

    def test_http_failures_do_not_fall_back_or_expose_response(self):
        cases = [(404, b'not found secret=hidden'), (404, encoded({'dirname': self.release})),
                 (404, encoded(dict(MISSING, error_type='oauth2'))),
                 (404, encoded(dict(MISSING, dirname=self.release))),
                 (401, encoded(MISSING)), (429, encoded(MISSING)), (500, encoded(MISSING)), (302, b'secret=hidden')]
        for status, body in cases:
            with self.subTest(status=status, body=body):
                read = Mock(side_effect=http_error(status, body))
                with self.assertRaises(ValueError) as caught:
                    x.lookup(self.release, read)
                self.assertNotIn('secret', str(caught.exception))
                read.assert_called_once()

    def test_json_and_schema_errors_are_not_missing_releases(self):
        for body in (b'', b'{', b'\xff', b'[]', b'null', b'"string"', encoded({}),
                     encoded({'dirname': ''}), encoded({'dirname': '   '}), encoded({'dirname': 1}),
                     encoded({'dirname': 'bad\nname'}), encoded({'dirname': 'bad\x1bname'}),
                     encoded({'error': 'id_not_found'}), encoded({'error_type': 'api', 'error': 'denied'}),
                     b'{"dirname":"Example","dirname":"Other"}', b'x' * (x.LIMIT + 1)):
            with self.subTest(body=body[:70]):
                read = Mock(return_value=body)
                with self.assertRaises(ValueError):
                    x.lookup(self.release, read)
                read.assert_called_once()

    def test_404_body_is_bounded_and_injected_network_errors_are_safe(self):
        read = Mock(side_effect=http_error(404, b'x' * (x.LIMIT + 1)))
        with self.assertRaisesRegex(ValueError, 'Größenlimit'):
            x.lookup(self.release, read)
        with self.assertRaises(ValueError) as caught:
            x.lookup(self.release, Mock(side_effect=URLError('secret=hidden')))
        self.assertNotIn('secret', str(caught.exception))


class NameTests(unittest.TestCase):
    canonical = 'Example.2026.German.1080p-GROUP'

    def run_check(self, release, names):
        return x.check(release, names, read=Mock(return_value=encoded({'dirname': self.canonical})))

    def test_case_only_mkv_stem_changes_preserve_directory_and_extension(self):
        lower = self.canonical.lower()
        names = [lower + '.mkv', 'Nested/' + lower + '.MKV', lower + '.nfo', 'Subs/sub.idx']
        original = list(names)
        report, changes = self.run_check(lower, names)
        self.assertEqual(changes, {lower + '.mkv': self.canonical + '.mkv',
                                  'Nested/' + lower + '.MKV': 'Nested/' + self.canonical + '.MKV'})
        self.assertEqual(names, original)
        self.assertIn('2 MKV-Namenskorrekturen geplant', report)
        self.assertIn(f'"{lower}.mkv" -> "{self.canonical}.mkv"', report)
        self.assertNotIn('Subs/sub.idx', report)
        self.assertNotIn('CRC', report)

    def test_exact_name_requires_no_correction(self):
        report, changes = self.run_check(self.canonical, [self.canonical + '.mkv'])
        self.assertEqual(changes, {})
        self.assertIn('0 MKV-Namenskorrekturen geplant', report)

    def test_short_scene_names_other_formats_and_pack_episodes_remain_unchanged(self):
        for names in (['short-group.mkv'], ['Example.S01E01-GROUP.mkv', 'Example.S01E02-GROUP.mkv'],
                      [self.canonical.lower() + '.mp4', self.canonical.lower() + '.nfo'], []):
            with self.subTest(names=names):
                report, changes = self.run_check(self.canonical, names)
                self.assertEqual(changes, {})
                self.assertIn('keine Korrektur ableiten', report)

    def test_differences_beyond_case_stop_without_fuzzy_match(self):
        release = 'Example.2026.German.720p-GROUP'
        with self.assertRaises(ValueError) as caught:
            self.run_check(release, [release + '.mkv'])
        self.assertIn(release, str(caught.exception))
        self.assertIn(self.canonical, str(caught.exception))

    def test_collision_is_atomic_and_checks_all_planned_names(self):
        names = [self.canonical.lower() + '.mkv', self.canonical + '.mkv', 'Subs/name.srt']
        original = list(names)
        with self.assertRaisesRegex(ValueError, 'Dateikonflikt'):
            self.run_check(self.canonical, names)
        self.assertEqual(names, original)
        with self.assertRaisesRegex(ValueError, 'Dateikonflikt'):
            self.run_check(self.canonical, ['same.nfo', 'same.nfo'])
        with self.assertRaisesRegex(ValueError, 'Datei-/Ordnerkonflikt'):
            self.run_check(self.canonical, [self.canonical.lower() + '.mkv',
                                           self.canonical + '.mkv/extra.nfo'])

    def test_disabled_has_no_network_and_invalid_switch_fails(self):
        read = Mock(side_effect=AssertionError('No network expected'))
        report, changes = x.check(self.canonical, enabled='false', read=read)
        self.assertIn('deaktiviert', report)
        self.assertEqual(changes, {})
        read.assert_not_called()
        for value in ('TRUE', 'yes', '', True, None, []):
            with self.assertRaises(ValueError):
                x.check(self.canonical, enabled=value, read=read)
        read.assert_not_called()

    def test_unsafe_input_names_and_invalid_release_fail(self):
        for name in ('/absolute.mkv', '../relative.mkv', './relative.mkv', 'nested//file.mkv',
                     'nested\\file.mkv', '', '.', 'bad\nname.mkv'):
            with self.assertRaises(ValueError):
                self.run_check(self.canonical, [name])
        for release in (None, '', '  ', 'bad\nrelease'):
            read = Mock()
            with self.assertRaises(ValueError):
                x.lookup(release, read)
            read.assert_not_called()


if __name__ == '__main__':
    unittest.main()

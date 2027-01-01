import contextlib
import json
import io
import os
import sys
from pathlib import Path
import tempfile
import unittest
import zlib
from unittest.mock import patch
from urllib.error import HTTPError
import radarr_extras
import radarr_transit as r
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import srrdb_check
import xrel_check


class TransitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.base = self.root / 'transit'
        self.movie = self.root / 'movie'
        self.upload = self.root / 'upload'
        for p in (self.base / '_state', self.movie, self.upload):
            p.mkdir(parents=True)
        self.video = self.movie / 'renamed.mkv'
        self.video.write_bytes(b'original video bytes')
        self.manifest = {'destination': str(self.movie), 'files': []}
        self.job = 'a' * 64
        self.env = patch.dict(os.environ, CLIENT_UPLOAD_BASE=str(self.upload), CLIENT_SPECIAL_BASE=str(self.upload))
        self.env.start(); self.addCleanup(self.env.stop)
        if os.name == 'nt':
            mock = patch.object(r, 'locked', lambda p: contextlib.nullcontext())
            mock.start(); self.addCleanup(mock.stop)

    def extra(self, name, content=b'extras'):
        p = self.movie / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        self.manifest['files'].append({'path': str(p), 'sha256': r.digest(p)})
        return str(p)

    def test_short_name_handoff_is_protected_after_release_resolution(self):
        state = {'source': str(self.video), 'job': self.job, 'transitVideoName': 'grp-short_1080p.mkv',
                 'release': 'Film.2014.1080p-GRP', 'transitFolder': 'Film.2014.1080p-GRP'}
        for root in (self.base, self.upload):
            for name in ('grp-short_1080p', 'grp-short_1080p.mkv'):
                target = root / name
                target.touch()
                with self.assertRaisesRegex(ValueError, 'Alter Transit'):
                    r.check_old_blackhole(self.base, state)
                self.assertTrue(target.exists())
                target.unlink()
        old = self.base / '_state' / ('b' * 64 + '.json')
        previous = dict(source=str(self.video), release='grp-short_1080p', status='accepted_unverified')
        old.write_text(json.dumps(previous))
        with self.assertRaisesRegex(ValueError, 'Offene Übergabe'):
            r.check_old_blackhole(self.base, state)
        old.write_text(json.dumps(dict(previous, source='other.mkv')))
        r.check_old_blackhole(self.base, state)
        old.write_text(json.dumps(dict(previous, status='cleaned')))
        r.check_old_blackhole(self.base, state)

    def prepare_xrel(self, dry_run=True, canonical='Film.1080p-WeebPinn', release='Film.1080p-WEEBPINN',
                     folder='Original Folder'):
        manifest_path = self.root / 'extras.json'
        manifest_path.write_text(json.dumps(self.manifest), encoding='utf-8')
        config = dict(TRANSIT_BASE=str(self.base), RADARR_EXTRAS_MANIFEST=str(manifest_path),
                      RT_BASE=str(self.movie), RT_VIDEO=str(self.video), RT_VIDEO_NAME=release.lower()+'.mkv',
                      RT_FOLDER=folder, RT_RELEASE=release, RT_JOB=self.job,
                      RT_HASH='test-download', RT_DRY_RUN='true' if dry_run else 'false', XREL_CHECK='true')
        output = io.StringIO()
        with patch.dict(os.environ, config), patch.object(sys, 'argv', ['radarr_transit.py', 'prepare']), \
             patch.object(xrel_check, 'fetch', return_value=json.dumps({'dirname': canonical}).encode()), \
             contextlib.redirect_stdout(output):
            r.main()
        return json.loads(output.getvalue())

    def test_loose_direct_only_after_srrdb_confirms_absence(self):
        release = 'Film.1080p-Other'
        def prepare(dry=True):
            return self.prepare_xrel(dry_run=dry, canonical=release, release=release)
        with patch.object(srrdb_check, 'fetch', return_value=b'[]') as lookup:
            for scope in ('unknown', 'release'):
                self.manifest['sourceScope'] = scope
                self.assertEqual(prepare()['transitKind'], 'directory')
            self.manifest['sourceScope'] = 'shared'
            dry = prepare()
            self.assertEqual(dry['transitKind'], 'file')
            self.assertEqual(Path(dry['path']), self.base / (release + '.mkv'))
            self.assertFalse(Path(dry['path']).exists())
            self.assertFalse(list((self.base / '_state').glob('*.json')))
            live = prepare(False)
            self.assertEqual(lookup.call_count, 4)
        self.assertEqual(dry['path'], live['path'])
        self.assertTrue(Path(live['path']).samefile(self.video))
        self.assertFalse((self.base / 'Original Folder').exists())
        live['status'] = 'accepted_unverified'
        r.write(self.base / '_state' / (self.job + '.json'), live)
        qbit, _, _ = self.fake(live)
        r.cleanup(self.base, self.job, apply=True, qbit=qbit)
        self.assertFalse(Path(live['path']).exists())
        self.assertTrue(self.video.is_file())

    def test_loose_known_release_is_not_treated_as_missing(self):
        release = 'Film.1080p-Other'
        self.manifest['sourceScope'] = 'shared'
        with patch.object(srrdb_check, 'check_release', return_value=('srrDB OK', {}, True)):
            result = self.prepare_xrel(canonical=release, release=release)
        self.assertEqual(result['transitKind'], 'directory')
        with patch.object(srrdb_check, 'fetch', return_value=b'{"error":"unavailable"}'):
            with self.assertRaisesRegex(ValueError, 'Unerwartete Antwort'):
                self.prepare_xrel(dry_run=False, canonical=release, release=release)
        self.assertEqual(list(self.base.iterdir()), [self.base / '_state'])

    def test_xrel_correction_precedes_srrdb_and_preserves_source(self):
        corrected = 'Film.1080p-WeebPinn.mkv'
        def verify(release, folder, files, **kwargs):
            self.assertEqual(files, {corrected: str(self.video)})
            self.assertEqual(folder, 'Original Folder')
            return 'srrDB OK', {}, True
        with patch.object(srrdb_check, 'check_release', side_effect=verify) as check:
            dry = self.prepare_xrel()
            self.assertFalse((self.base / corrected).exists())
            self.assertFalse(list((self.base / '_state').glob('*.json')))
            live = self.prepare_xrel(dry_run=False)
            self.assertEqual(check.call_count, 2)
        for result in (dry, live):
            self.assertEqual(result['path'], str(self.base / corrected))
            self.assertEqual(result['transitVideoName'], corrected)
            self.assertEqual(result['files'][0]['relative'], corrected)
            self.assertEqual(result['files'][0]['source'], str(self.video))
        self.assertTrue((self.base / corrected).samefile(self.video))
        self.assertEqual(self.video.read_bytes(), b'original video bytes')
        self.assertFalse((self.movie / corrected).exists())

    def test_xrel_other_release_stops_before_srrdb_and_stage(self):
        with patch.object(srrdb_check, 'check_release') as check, patch.object(r, 'stage') as stage:
            with self.assertRaisesRegex(ValueError, 'xREL: Release-Name weicht ab'):
                self.prepare_xrel(dry_run=False, canonical='Different.1080p-WeebPinn')
            check.assert_not_called()
            stage.assert_not_called()
        self.assertEqual(self.video.read_bytes(), b'original video bytes')
        self.assertFalse(list((self.base / '_state').glob('*.json')))

    def test_srrdb_crc_names_only_in_transit_and_cleanup_inventory(self):
        self._check_srrdb_crc_names(replace_nfo=False)

    def prepare_redirect(self, release, target, dry_run=True):
        api = 'https://api.srrdb.com/v1/details/'
        original = b'Original NFO'
        details = {'name': target, 'files': [
            {'name': target.lower() + '.nfo', 'crc': f'{zlib.crc32(original):08X}'}],
            'archived-files': [{'name': target.lower() + '.mkv',
                                'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        def read(url, timeout):
            if url == api + release:
                raise HTTPError(url, 302, 'Found', {'Location': '/v1/details/' + target}, None)
            self.assertEqual(release.lower(), target.lower(), 'Different releases must not be fetched')
            if url == api + target:
                return io.BytesIO(json.dumps(details).encode())
            self.assertEqual(url, f'https://www.srrdb.com/download/file/{target}/{target.lower()}.nfo')
            return io.BytesIO(original)
        with patch.dict(os.environ, SRRDB_CHECK='true'), patch.object(srrdb_check, 'build_opener') as opener:
            opener.return_value.open.side_effect = read
            return self.prepare_xrel(dry_run=dry_run, canonical=release, release=release, folder=release)

    def test_srrdb_redirect_corrects_transit_directory_and_cleanup(self):
        release = 'Film.2021.German.DL.1080P.WEB.X264-TEAM'
        target = release.replace('German', 'GERMAN')
        dest = self.base / target
        video, nfo = target.lower() + '.mkv', target.lower() + '.nfo'
        state = self.base / '_state' / (self.job + '.json')
        dry = self.prepare_redirect(release, target)
        self.assertFalse(state.exists())
        self.assertFalse(dest.exists())
        self.assertEqual(list(self.movie.iterdir()), [self.video])
        live = self.prepare_redirect(release, target, dry_run=False)
        self.assertEqual(live, r.read(state))
        r.guard(live)  # The hook repeats the upload guard after it has staged the directory.
        for plan in (dry, live):
            self.assertEqual((plan['release'], plan['transitFolder'], plan['path']), (target, target, str(dest)))
            self.assertEqual(plan['transitVideoName'], video)
            self.assertEqual(plan['source'], str(self.video))
        self.assertEqual([p.name for p in self.base.iterdir() if not p.name.startswith('_')], [target])
        self.assertEqual({p.name for p in dest.iterdir()}, {video, nfo})
        self.assertTrue((dest / video).samefile(self.video))
        self.assertTrue((dest / nfo).samefile(self.movie / nfo))
        live['status'] = 'accepted_unverified'
        r.write(state, live)
        qbit, _, _ = self.fake(live)
        r.cleanup(self.base, self.job, apply=True, qbit=qbit)
        self.assertFalse(dest.exists())
        self.assertTrue((self.upload / target / video).samefile(self.video))
        self.assertEqual(self.video.read_bytes(), b'original video bytes')
        self.assertEqual((self.movie / nfo).read_bytes(), b'Original NFO')

    def test_srrdb_redirect_checks_both_spellings_before_staging(self):
        release, target = 'Film.German.1080p-GROUP', 'Film.GERMAN.1080p-GROUP'
        for root in (self.base, self.upload):
            for name in (release, target):
                with self.subTest(root=root.name, name=name):
                    occupied = root / name
                    occupied.mkdir()
                    with self.assertRaisesRegex(ValueError, 'Transit' if root == self.base else 'Upload-Ziel'):
                        self.prepare_redirect(release, target, dry_run=False)
                    self.assertFalse(list((self.base / '_state').glob('*.json')))
                    self.assertEqual(list(self.movie.iterdir()), [self.video])
                    occupied.rmdir()

    def test_srrdb_redirect_to_other_release_never_stages(self):
        with self.assertRaisesRegex(ValueError, 'HTTP 302'):
            self.prepare_redirect('Film.German.1080p-GROUP', 'Other.German.1080p-GROUP', dry_run=False)
        self.assertFalse(list((self.base / '_state').glob('*.json')))
        self.assertEqual(list(self.movie.iterdir()), [self.video])

    def test_sfv_only_vobsub_still_verifies_video_and_replaces_wrong_nfo(self):
        self._check_sfv_pair('Subs')

    def test_uppercase_sfv_folder_keeps_subs_in_transit_and_flat_library(self):
        self._check_sfv_pair('SUBS')

    def _check_sfv_pair(self, folder):
        release = 'Demo.2025.German.1080p-GROUP'
        nfo = Path(self.extra('demo.nfo', b'notes\r\n'))
        original = b'notes\n'
        self.extra('demo.idx', b'# VobSub index file, v7 (do not modify this line!)\n'
                   b'id: de, index: 0\ntimestamp: 00:00:01:000, filepos: 000000000\n')
        self.extra('demo.sub', (b'\x00\x00\x01\xba' + bytes(10) + b'\x00\x00\x01\xbd').ljust(2048, b'\0'))
        details = {'name': release, 'files': [
            {'name': 'demo.nfo', 'crc': f'{zlib.crc32(original):08X}'},
            {'name': f'{folder}/demo-subs.sfv', 'crc': '12345678'}],
            'archived-files': [{'name': 'demo.mkv', 'crc': f'{zlib.crc32(self.video.read_bytes()):08X}'}]}
        def read(url):
            if url.endswith('/demo.nfo'):
                return original
            self.assertTrue(url.endswith('/details/' + release), url)
            return json.dumps(details).encode()
        with patch.dict(os.environ, RT_NFO=str(nfo)), patch.object(srrdb_check, 'fetch', side_effect=read), \
             contextlib.redirect_stderr(io.StringIO()) as log:
            result = self.prepare_xrel(dry_run=False, canonical=release, release=release, folder=release)
        self.assertIn('srrDB WARNUNG: Untertitel nur lokal geprüft.', log.getvalue())
        dest = self.base / release
        self.assertEqual({p.relative_to(dest).as_posix() for p in r.inventory(self.base, result)},
                         {'demo.mkv', 'demo.nfo', 'Subs/demo.idx', 'Subs/demo.sub'})
        self.assertEqual([p.name for p in dest.iterdir() if p.is_dir()], ['Subs'])
        self.assertFalse((self.movie / 'Subs').exists())
        self.assertTrue((dest / 'demo.mkv').samefile(self.video))
        self.assertTrue((dest / 'demo.nfo').samefile(nfo))
        self.assertEqual(nfo.read_bytes(), original)
        for name in ('demo.idx', 'demo.sub'):
            self.assertEqual((dest / 'Subs' / name).read_bytes(), (self.movie / name).read_bytes())

    def test_srrdb_renamed_and_wrong_nfo_verified_before_library_commit(self):
        self._check_srrdb_crc_names(replace_nfo=True)

    def _check_srrdb_crc_names(self, replace_nfo):
        release = 'Movie.2020.German.1080p-GROUP'
        local, original = 'Movie 2020 German 1080p-GROUP', 'grp-movie-1080p'
        download, preview = self.root / release, self.root / 'preview'
        (download / 'Subs').mkdir(parents=True)
        preview.mkdir()
        extras = {local + '.nfo': b'Original NFO'}
        for suffix in ('.idx', '.sub', '-forced.idx', '-forced.sub'):
            extras['Subs/' + local + suffix] = suffix.encode()
        for name, data in extras.items():
            (download / name).write_bytes(data)
        manifest = self.root / 'extras.json'
        radarr_extras.sync(download, preview, manifest)
        sources = {**extras, local + '.mkv': self.video.read_bytes()}
        expected = {name.replace(local, original): data for name, data in sources.items()}
        if replace_nfo:
            expected[original + '.nfo'] = b'Verified replacement bytes'
        rows = [{'name': name, 'crc': f'{zlib.crc32(data):08X}'} for name, data in expected.items()]
        details = {'name': release, 'files': rows[:1], 'archived-files': rows[1:]}
        def read(url):
            if url.endswith('/' + original + '.nfo'):
                self.assertTrue(replace_nfo)
                return expected[original + '.nfo']
            return json.dumps(details).encode()
        config = dict(TRANSIT_BASE=str(self.base), RADARR_EXTRAS_MANIFEST=str(manifest),
                      RADARR_EXTRAS_PREVIEW=str(preview), RT_BASE=str(self.movie),
                      radarr_moviefile_sourcefolder=str(download), radarr_moviefile_scenename=release,
                      radarr_moviefile_sourcepath=str(download / (local + '.mkv')),
                      RT_SOURCE_KIND='usenet', radarr_download_client_type='NZBGet',
                      RT_VIDEO=str(self.video), RT_VIDEO_NAME=local + '.mkv',
                      RT_NFO=str(preview / (local + '.nfo')), RT_FOLDER=release, RT_RELEASE=release,
                      RT_JOB=self.job, RT_HASH='test-download', RT_DRY_RUN='true', XREL_CHECK='true')
        dest = self.base / release
        source_nfo = download / (local + '.nfo')
        old_link = self.root / 'before-import.nfo'
        os.link(source_nfo, old_link)
        with patch.dict(os.environ, config), patch.object(sys, 'argv', ['radarr_transit.py', 'prepare']), \
             patch.object(xrel_check, 'fetch', return_value=json.dumps({'dirname': release}).encode()), \
             patch.object(srrdb_check, 'fetch', side_effect=read) as fetch:
            with contextlib.redirect_stdout(io.StringIO()) as dry:
                r.main()
            self.assertFalse(dest.exists())
            self.assertEqual(list(self.movie.iterdir()), [self.video])
            self.assertTrue(source_nfo.samefile(old_link))
            self.assertEqual(source_nfo.read_bytes(), extras[local + '.nfo'])
            os.environ['RT_DRY_RUN'] = 'false'
            with contextlib.redirect_stdout(io.StringIO()) as live:
                r.main()
            self.assertEqual(fetch.call_count, 4 if replace_nfo else 2)
        state = r.read(self.base / '_state' / (self.job + '.json'))
        self.assertEqual(state, json.loads(live.getvalue()))
        for plan in (json.loads(dry.getvalue()), state):
            self.assertEqual(plan['transitVideoName'], original + '.mkv')
            self.assertEqual({item['relative'] for item in plan['files']}, set(expected))
        self.assertTrue((dest / (original + '.mkv')).samefile(self.video))
        transit_nfo = dest / (original + '.nfo')
        saved = next(x['snapshot'] for x in state['files'] if x['relative'] == original + '.nfo')
        self.assertTrue(transit_nfo.samefile(saved))
        library_nfo = self.movie / (local + '.nfo')
        self.assertEqual(transit_nfo.samefile(library_nfo), replace_nfo)
        self.assertFalse(library_nfo.samefile(source_nfo))
        self.assertEqual(old_link.read_bytes(), extras[local + '.nfo'])
        self.assertEqual(source_nfo.samefile(old_link), not replace_nfo)
        self.assertEqual({p.relative_to(dest).as_posix(): p.read_bytes()
                          for p in r.inventory(self.base, state)}, expected)
        qbit, torrent, _ = self.fake(state)
        self.assertEqual(r.verify_target(qbit, state, r.inventory(self.base, state)), torrent['hash'])
        restored = {**extras, local + '.nfo': expected[original + '.nfo']}
        library = {**restored, 'renamed.mkv': b'original video bytes'}
        for folder, contents in ((download, restored), (self.movie, library)):
            self.assertEqual({p.relative_to(folder).as_posix(): p.read_bytes()
                              for p in folder.rglob('*') if p.is_file()}, contents)
        if replace_nfo:
            (download / (local + '.nfo')).write_bytes(b'Later upgrade')
            radarr_extras.sync(download, self.movie, manifest)
            self.assertEqual(library_nfo.read_bytes(), b'Later upgrade')
            self.assertFalse(library_nfo.samefile(transit_nfo))
            self.assertEqual(transit_nfo.read_bytes(), expected[original + '.nfo'])
            self.assertEqual(len(r.inventory(self.base, state)), 6)

    def test_other_manifest_nfos_cannot_be_hidden_by_preselection(self):
        self.extra('one.nfo')
        self.extra('Release/two.NFO')
        r.check_nfo_candidates(self.manifest, 'Release', {'other/original.nfo'})
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige NFO') as failure:
            r.check_nfo_candidates(self.manifest, 'Release', {'original.nfo'})
        text = str(failure.exception)
        self.assertNotIn(str(self.movie), text)
        self.assertEqual(json.loads(text.partition(' Kandidaten: ')[2]),
                         dict(names=['one.nfo', 'two.NFO'], identical=True))

    def test_conflicting_nfo_contents_are_reported_without_selecting_a_file(self):
        self.extra('film.nfo', b'first')
        self.extra('film(1).nfo', b'other')
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige NFO') as failure:
            r.check_nfo_candidates(self.manifest, 'Release', {'film.nfo'})
        pair = json.loads(str(failure.exception).partition(' Kandidaten: ')[2])
        self.assertEqual(pair, dict(names=['film.nfo', 'film(1).nfo'], identical=False))
        self.assertEqual((self.movie / 'film.nfo').read_bytes(), b'first')
        self.assertEqual((self.movie / 'film(1).nfo').read_bytes(), b'other')

    def duplicates(self, kind='usenet', *, source_name='movie.nfo', duplicate=b'local\r\n', original=b'original\n'):
        release = 'Movie.2024.German.1080p-GROUP'
        download, preview = self.root / release, self.root / 'preview'
        download.mkdir()
        preview.mkdir()
        self.dest = self.base / release
        self.download = download
        self.nfo_pair = {source_name: b'local\r\n', 'movie(1).nfo': duplicate}
        for name, data in self.nfo_pair.items():
            path = download / name
            path.write_bytes(data)
            os.link(path, self.movie / name)
        (self.movie / 'unrelated.nfo').write_bytes(b'preserve')
        (download / 'movie.srt').write_bytes(b'subtitle')
        manifest = self.root / 'extras.json'
        self.settings = dict(TRANSIT_BASE=str(self.base), RADARR_EXTRAS_MANIFEST=str(manifest),
                             RADARR_EXTRAS_PREVIEW=str(preview), RT_BASE=str(self.movie),
                             radarr_moviefile_sourcefolder=str(download), radarr_moviefile_scenename=release,
                             radarr_moviefile_sourcepath=str(download / 'movie.mkv'),
                             radarr_download_client_type={'blackhole':'Usenet Blackhole', 'torrent':'qBittorrent',
                                                         'usenet':'SABnzbd'}[kind],
                             RT_SOURCE_KIND=kind, RT_VIDEO=str(self.video), RT_VIDEO_NAME='movie.mkv',
                             RT_NFO=str(preview / source_name) if source_name == 'movie.nfo' else '',
                             RT_FOLDER=release, RT_RELEASE=release, RT_JOB=self.job, RT_HASH='test-download',
                             RT_DRY_RUN='false', SRRDB_CHECK='true', XREL_CHECK='false', RT_REQUIRED_NFO_GROUP='GROUP')
        radarr_extras.capture(download, preview, manifest, self.video, self.settings)
        def entry(name, data):
            return dict(name=name, crc=f'{zlib.crc32(data):08X}')
        self.reference = dict(name=release, files=[entry('movie.nfo', original)],
                              **{'archived-files': [entry('movie.mkv', self.video.read_bytes()),
                                                    entry('Subs/movie.srt', b'subtitle')]})
        self.nfo_bytes = original
        self.downloads = []
        def read(url):
            if url.endswith('/movie.nfo'):
                self.downloads.append(url)
                return self.nfo_bytes
            self.assertTrue(url.endswith('/details/' + release), url)
            return json.dumps(self.reference).encode()
        self.enterContext(patch.object(srrdb_check, 'fetch', side_effect=read))

    def prepare_duplicates(self, **overrides):
        output = io.StringIO()
        with patch.dict(os.environ, {**self.settings, **overrides}), \
             patch.object(sys, 'argv', ['radarr_transit.py', 'prepare']), contextlib.redirect_stdout(output):
            r.main()
        return json.loads(output.getvalue())

    def assert_pair_unmodified(self):
        for name, data in self.nfo_pair.items():
            self.assertEqual((self.download / name).read_bytes(), data)
            self.assertTrue((self.movie / name).samefile(self.download / name))
        self.assertEqual((self.movie / 'unrelated.nfo').read_bytes(), b'preserve')

    def assert_one_original(self, *, torrent=False, downloads=1):
        self.assertEqual(len(self.downloads), downloads)
        original = self.movie / 'movie.nfo'
        self.assertEqual(original.read_bytes(), self.nfo_bytes)
        self.assertFalse((self.movie / 'movie(1).nfo').exists())
        self.assertEqual((self.movie / 'unrelated.nfo').read_bytes(), b'preserve')
        self.assertEqual((self.movie / 'movie.srt').read_bytes(), b'subtitle')
        state = r.read(self.base / '_state' / (self.job + '.json'))
        self.assertEqual({p.relative_to(self.dest).as_posix() for p in r.inventory(self.base, state)},
                         {'movie.nfo', 'movie.mkv', 'Subs/movie.srt'})
        self.assertTrue(original.samefile(self.dest / 'movie.nfo'))
        self.assertFalse(original.samefile(self.download / 'movie.nfo'))
        records = r.read(Path(self.settings['RADARR_EXTRAS_MANIFEST']))
        self.assertEqual({p['path'] for p in records['files']}, {str(original), str(self.movie / 'movie.srt')})
        source = {p.name:p.read_bytes() for p in self.download.glob('*.nfo')}
        self.assertEqual(source, self.nfo_pair if torrent else {'movie.nfo': self.nfo_bytes})

    def test_srrdb_identical_duplicates_preselected_one_is_not_enough(self):
        self.duplicates()
        os.link(self.download / 'movie.nfo', self.root / 'untouched')
        self.prepare_duplicates()
        self.assert_one_original()
        self.assertEqual((self.root / 'untouched').read_bytes(), b'local\r\n')

    def test_srrdb_duplicates_blackhole_neither_name_matches(self):
        self.duplicates('blackhole', source_name='other.nfo')
        self.prepare_duplicates()
        self.assert_one_original()
        self.assertFalse((self.movie / 'other.nfo').exists())

    def test_srrdb_duplicates_preserve_torrent_files_and_links(self):
        self.duplicates('torrent')
        before = {name:(self.download / name).stat() for name in self.nfo_pair}
        self.prepare_duplicates()
        self.assert_one_original(torrent=True)
        for name, info in before.items():
            self.assertTrue(os.path.samestat(info, (self.download / name).stat()))

    def test_srrdb_duplicates_reuse_exact_bytes_without_downloading(self):
        self.duplicates(original=b'local\r\n')
        self.prepare_duplicates()
        self.assert_one_original(downloads=0)

    def test_srrdb_duplicates_dry_run_and_crc_failure_leave_originals(self):
        self.duplicates(duplicate=b'other')
        dry = self.prepare_duplicates(RT_DRY_RUN='true')
        self.assertEqual([x['relative'] for x in dry['files'] if x['relative'].endswith('.nfo')], ['movie.nfo'])
        self.assert_pair_unmodified()
        self.nfo_bytes = b'wrong response'
        with self.assertRaisesRegex(ValueError, 'CRC32'):
            self.prepare_duplicates()
        self.assert_pair_unmodified()
        self.assertFalse(self.dest.exists())
        self.assertEqual(list((self.base / '_state').iterdir()), [])

    def test_srrdb_duplicates_require_reference_and_dedicated_folder(self):
        self.duplicates(duplicate=b'other')
        self.reference = []
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige NFO'):
            self.prepare_duplicates()
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige NFO'):
            self.prepare_duplicates(SRRDB_CHECK='false')
        manifest = Path(self.settings['RADARR_EXTRAS_MANIFEST'])
        for scope in ('unknown', 'shared'):
            r.write(manifest, dict(r.read(manifest), sourceScope=scope))
            with self.assertRaisesRegex(ValueError, 'Mehrdeutige NFO'):
                self.prepare_duplicates()
        self.assertFalse(self.downloads)
        self.assert_pair_unmodified()

    def test_srrdb_different_nfos_keep_matching_original_without_download(self):
        self.duplicates(duplicate=b'other', original=b'local\r\n')
        before = (self.download / 'movie.nfo').stat()
        self.prepare_duplicates(RT_NFO='')
        self.assert_one_original(downloads=0)
        self.assertTrue(os.path.samestat(before, (self.download / 'movie.nfo').stat()))

    def test_srrdb_different_nfos_prefer_crc_over_name_and_keep_matching_inode(self):
        original = b'Correct movie tt1234567\n'
        self.duplicates('blackhole', duplicate=original, original=original)
        match = (self.download / 'movie(1).nfo').stat()
        os.link(self.download / 'movie.nfo', self.root / 'old-link')
        self.prepare_duplicates(RT_DRY_RUN='true', radarr_movie_imdbid='tt1234567')
        self.assert_pair_unmodified()
        self.assertFalse(self.downloads)
        self.prepare_duplicates(radarr_movie_imdbid='tt1234567')
        self.assert_one_original(downloads=0)
        self.assertTrue(os.path.samestat(match, (self.download / 'movie.nfo').stat()))
        self.assertEqual((self.root / 'old-link').read_bytes(), b'local\r\n')

    def test_srrdb_different_nfos_without_match_fetch_once(self):
        self.duplicates(duplicate=b'other')
        self.prepare_duplicates(RT_NFO='')
        self.assert_one_original()

    def test_srrdb_different_nfos_keep_torrent_files_even_on_match(self):
        self.duplicates('torrent', duplicate=b'original\n')
        before = {name:(self.download / name).stat() for name in self.nfo_pair}
        self.prepare_duplicates(RT_NFO='')
        self.assert_one_original(torrent=True, downloads=0)
        for name, info in before.items():
            self.assertTrue(os.path.samestat(info, (self.download / name).stat()))

    def test_srrdb_different_nfos_missing_reference_crc_does_not_guess(self):
        self.duplicates(duplicate=b'original\n')
        self.reference['files'][0]['crc'] = None
        with self.assertRaisesRegex(ValueError, 'CRC32'):
            self.prepare_duplicates()
        self.assertFalse(self.downloads)
        self.assert_pair_unmodified()

    def test_srrdb_different_nfos_imdb_checked_on_crc_winner_only(self):
        other = b'IMDb tt9876543\n'
        self.duplicates(duplicate=other, original=other)
        with self.assertRaisesRegex(ValueError, 'IMDb'):
            self.prepare_duplicates(radarr_movie_imdbid='tt1234567')
        self.assertFalse(self.downloads)
        self.assert_pair_unmodified()
        self.assertFalse(self.dest.exists())

    def test_srrdb_duplicates_rollback_on_staging_failure(self):
        self.duplicates(duplicate=b'original\n')
        manifest = Path(self.settings['RADARR_EXTRAS_MANIFEST'])
        before = manifest.read_bytes()
        link = os.link
        def fail_snapshot(src, dest, **kwargs):
            if Path(dest).suffix == '.extra':
                raise OSError('link failure')
            link(src, dest, **kwargs)
        with patch.object(os, 'link', side_effect=fail_snapshot), self.assertRaisesRegex(OSError, 'link failure'):
            self.prepare_duplicates()
        self.assert_pair_unmodified()
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.movie / 'movie.srt').exists())
        self.assertEqual(manifest.read_bytes(), before)

    def test_srrdb_duplicate_download_removed_between_capture_and_staging(self):
        self.duplicates()
        for path in self.download.iterdir():
            path.unlink()
        self.download.rmdir()
        self.prepare_duplicates()
        self.assertFalse(self.download.exists())
        self.assertTrue((self.movie / 'movie.nfo').samefile(self.dest / 'movie.nfo'))
        self.assertFalse((self.movie / 'movie(1).nfo').exists())

    def test_srrdb_duplicate_source_not_changed_on_client_mismatch(self):
        self.duplicates('torrent')
        with self.assertRaisesRegex(ValueError, 'Download-Client'):
            self.prepare_duplicates(RT_SOURCE_KIND='usenet')
        self.assert_pair_unmodified()
        self.assertFalse(self.dest.exists())

    def test_srrdb_duplicate_imdb_conflict_before_any_changes(self):
        self.duplicates(original=b'https://www.imdb.com/title/tt1234567/')
        with self.assertRaisesRegex(ValueError, 'IMDb'):
            self.prepare_duplicates(radarr_movie_imdbid='tt9876543')
        self.assert_pair_unmodified()
        self.assertFalse(self.dest.exists())

    def test_xrel_name_survives_srrdb_nfo_switch_to_release_folder(self):
        with patch.object(srrdb_check, 'check_release', return_value=('srrDB OK', {'original.nfo': b'Original NFO\n'}, True)):
            result = self.prepare_xrel()
        self.assertEqual(result['transitKind'], 'directory')
        self.assertEqual(result['path'], str(self.base / 'Original Folder'))
        self.assertEqual(result['transitVideoName'], 'Film.1080p-WeebPinn.mkv')
        self.assertEqual([item['relative'] for item in result['files']], ['Film.1080p-WeebPinn.mkv', 'original.nfo'])
        self.assertEqual(result['source'], str(self.video))
        self.assertFalse((self.movie / 'original.nfo').exists())
        self.assertFalse((self.base / 'Original Folder').exists())

    def plan(self, group='GROUP', name='original.mkv', nfo='', folder='Release'):
        return r.plan(self.base, self.movie, self.video, name, folder, 'Film.1080p-' + group, self.job, self.manifest, nfo)

    def prepared(self, group='GROUP', nfo=''):
        s = self.plan(group, nfo=nfo)
        r.stage(self.base, s)
        s.update(status='accepted_unverified', submittedAt='2026-09-12T10:00:00Z', updatedAt='2026-09-12T10:00:01Z')
        r.write(self.base / '_state' / (self.job + '.json'), s)
        return s

    def fake(self, s, nested=False):
        root = self.upload / (s['transitFolder'] if nested else Path(s['path']).name)
        target_files = []
        for item in s['files']:
            dst = (root / Path(s['path']).name if nested else root) if s['transitKind'] == 'file' else root / item['relative']
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.link(item.get('snapshot', item['source']), dst)
            target_files.append(dict(name=dst.relative_to(self.upload).as_posix(), size=item['size'], progress=1))
        content = str(dst) if s['transitKind'] == 'file' or len(s['files']) == 1 else str(root)
        torrent = dict(hash='e' * 40, content_path=content, save_path=str(self.upload), progress=1, amount_left=0, state='stalledUP')
        class Fake:
            def get(inner, path):
                return [torrent] if path == '/torrents/info' else target_files
        return Fake(), torrent, target_files

    def test_groups_case_insensitive_exact(self):
        for group in ('snk', 'SNK', 'WeebPinn', 'wEEbpINn', 'DRiFTKiNG', 'driftking'):
            self.assertEqual(self.plan(group)['transitKind'], 'file')
        for group in ('snk2', 'xWeebPinn', 'GROUP', '', 'DRiFTKiNG.extra'):
            self.assertEqual(self.plan(group)['transitKind'], 'directory')

    def test_subtitle_forces_folder(self):
        self.extra('a.idx'); self.extra('a.sub')
        s = self.plan('snk')
        self.assertEqual(s['transitKind'], 'directory')
        self.assertEqual([x['relative'] for x in s['files']], ['original.mkv', 'Subs/a.idx', 'Subs/a.sub'])

    def test_distinct_subtitle_directories_do_not_create_a_pair(self):
        self.extra('Subs/a.idx')
        self.extra('SUBS/a.sub')
        with self.assertRaisesRegex(ValueError, 'Mehrdeutige Schreibweise'):
            self.plan()

    def test_ifo_and_sup_in_subs_once(self):
        self.extra('original.IFO')
        self.extra('Subs/original.de.SUP')
        s = self.plan('snk')
        self.assertEqual(s['transitKind'], 'directory')
        self.assertEqual([x['relative'] for x in s['files']],
                         ['original.mkv', 'Subs/original.IFO', 'Subs/original.de.SUP'])

    def test_nfo_forces_folder(self):
        nfo = self.extra('release.nfo')
        self.assertEqual(self.plan('snk', nfo=nfo)['transitKind'], 'directory')

    def test_sfv_excluded(self):
        self.extra('checksum.sfv')
        self.assertEqual(len(self.plan('snk')['files']), 1)
        self.assertEqual(self.plan('snk')['transitKind'], 'file')

    def test_mp4_keeps_folder(self):
        self.assertEqual(self.plan('snk', name='original.mp4')['transitKind'], 'directory')

    def test_repeated_folder_and_subs(self):
        nfo = self.extra('Release/Release/original.nfo')
        self.extra('Release/Release/sUbS/de/a.idx')
        self.extra('Other/a.srt')
        s = self.plan(nfo=nfo)
        self.assertEqual([x['relative'] for x in s['files']], ['original.mkv', 'original.nfo', 'Subs/de/a.idx', 'Subs/Other/a.srt'])
        self.assertEqual(r.collapse('release/a.srt', 'Release'), 'release/a.srt')

    def test_collision_before_staging(self):
        self.extra('Release/a.srt'); self.extra('a.srt')
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(list(self.base.iterdir()), [self.base / '_state'])

    def test_target_guard_folder(self):
        s = self.plan()
        (self.upload / 'Release').mkdir()
        with self.assertRaises(ValueError):
            r.stage(self.base, s)
        self.assertFalse(Path(s['path']).exists())
        self.assertEqual(list((self.base / '_state').iterdir()), [])

    def test_target_guard_direct_nested(self):
        s = self.plan('snk')
        (self.upload / 'original').mkdir()
        with self.assertRaises(ValueError):
            r.guard(s)

    def test_target_guard_direct_file(self):
        s = self.plan('snk')
        (self.upload / 'original.mkv').write_bytes(b'old')
        with self.assertRaises(ValueError):
            r.guard(s)

    def test_target_base_missing(self):
        self.upload.rmdir()
        with self.assertRaises(ValueError):
            r.guard(self.plan())

    def test_snapshot_survives_library_nfo_upgrade(self):
        nfo = self.extra('release.nfo')
        s = self.prepared(nfo=nfo)
        Path(nfo).unlink(); Path(nfo).write_bytes(b'new release nfo')
        self.assertEqual(len(r.inventory(self.base, s)), 2)

    def test_corrupt_snapshot_rejected(self):
        nfo = self.extra('release.nfo')
        s = self.prepared(nfo=nfo)
        Path(s['files'][1]['snapshot']).write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            r.inventory(self.base, s)

    def test_unexpected_transit_content_rejected(self):
        s = self.prepared()
        (Path(s['path']) / 'extra.mkv').write_bytes(b'old')
        with self.assertRaises(ValueError):
            r.inventory(self.base, s)

    def test_changed_library_video_rejected(self):
        s = self.prepared()
        self.video.unlink(); self.video.write_bytes(b'replacement')
        with self.assertRaises(ValueError):
            r.inventory(self.base, s)

    def test_unsafe_paths(self):
        for rel in ('../a', '/a', 'a/../b', 'a\\b', '.hidden/a'):
            with self.assertRaises(ValueError):
                r.safe_rel(rel)

    def test_check_then_cleanup_folder(self):
        s = self.prepared()
        q, t, f = self.fake(s)
        r.cleanup(self.base, self.job, qbit=q)
        self.assertTrue(Path(s['path']).exists())
        r.cleanup(self.base, self.job, True, qbit=q)
        self.assertFalse(Path(s['path']).exists())
        self.assertTrue(self.video.exists())
        self.assertTrue((self.upload / 'Release' / 'original.mkv').exists())

    def test_cleanup_direct(self):
        s = self.prepared('snk')
        q, t, f = self.fake(s)
        r.cleanup(self.base, self.job, True, qbit=q)
        self.assertFalse(Path(s['path']).exists())
        self.assertTrue(self.base.is_dir())
        self.assertEqual(r.read(self.base / '_state' / (self.job + '.json'))['status'], 'cleaned')

    def test_cleanup_direct_wrapped_by_uppollo(self):
        s = self.prepared('snk')
        q, t, f = self.fake(s, nested=True)
        r.cleanup(self.base, self.job, True, qbit=q)
        self.assertFalse(Path(s['path']).exists())

    def test_incomplete_torrent_preserved(self):
        s = self.prepared()
        q, t, f = self.fake(s); t['progress'] = .9
        with self.assertRaises(ValueError):
            r.cleanup(self.base, self.job, True, qbit=q)
        self.assertTrue(Path(s['path']).exists())

    def test_wrong_torrent_file_preserved(self):
        s = self.prepared()
        q, t, f = self.fake(s); f[0]['size'] += 1
        with self.assertRaises(ValueError):
            r.cleanup(self.base, self.job, True, qbit=q)

    def test_dupe_cleanup_keeps_backups(self):
        nfo = self.extra('release.nfo')
        s = self.prepared(nfo=nfo)
        class Empty:
            def get(self, endpoint): return []
        r.cleanup(self.base, self.job, True, True, Empty())
        self.assertTrue(Path(s['files'][1]['snapshot']).exists())
        self.assertTrue(self.video.exists())
        self.assertEqual(r.read(self.base / '_state' / (self.job + '.json'))['status'], 'skipped_duplicate')

    def test_dupe_direct_cleanup(self):
        s = self.prepared('snk')
        class Empty:
            def get(self, endpoint): return []
        r.cleanup(self.base, self.job, True, True, Empty())
        self.assertFalse(Path(s['path']).exists())

    def test_qbit_using_transit_blocks_dupe(self):
        s = self.prepared('snk')
        class Busy:
            def get(inner, endpoint):
                return [dict(content_path=s['path'], save_path=str(self.base))]
        with self.assertRaises(ValueError):
            r.cleanup(self.base, self.job, True, True, Busy())

    def test_shared_transit_blocks_cleanup(self):
        s = self.prepared()
        other = dict(s, job='b' * 64)
        r.write(self.base / '_state' / ('b' * 64 + '.json'), other)
        with self.assertRaises(ValueError):
            r.cleanup(self.base, self.job, True, True)

    def test_archived_job_does_not_block_new_cleanup(self):
        s = self.prepared()
        other = dict(s, job='b' * 64, status='archived')
        r.write(self.base / '_state' / ('b' * 64 + '.json'), other)
        q, t, f = self.fake(s)
        r.cleanup(self.base, self.job, True, qbit=q)
        self.assertFalse(Path(s['path']).exists())

    def test_old_inventory_rejected(self):
        with self.assertRaises(ValueError):
            r.inventory(self.base, {'path': str(self.base / 'Release')})

    def test_legacy_dupe_reports_manual_without_changes(self):
        s = self.prepared()
        s.pop('job'); s.pop('manifestVersion'); s.pop('files')
        file = self.base / '_state' / (self.job + '.json')
        r.write(file, s)
        before = file.read_bytes()
        event = dict(path=s['path'], start=r.epoch(s['submittedAt']), finish=r.epoch(s['updatedAt']) + 1)
        output = io.StringIO()
        with patch.dict(os.environ, TRANSIT_BASE=str(self.base)), patch.object(r.sys, 'argv', ['test', 'duplicates', '--apply', str(event['finish'] + 10)]), patch.object(r, 'dupe_events', return_value=([event], [(s['path'], event['start'])])), patch.object(r, 'cleanup') as cleanup, contextlib.redirect_stdout(output):
            r.main()
        cleanup.assert_not_called()
        self.assertIn('DUPE MANUELL:', output.getvalue())
        self.assertEqual(file.read_bytes(), before)
        self.assertTrue(Path(s['path']).exists())

    def test_new_inventory_missing_job_still_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Falsche Job-Zuordnung'):
            r.supports_cleanup({'manifestVersion': 1}, self.job)

    def test_mismatched_job_still_rejected(self):
        for version in (None, 1):
            with self.assertRaisesRegex(ValueError, 'Falsche Job-Zuordnung'):
                r.supports_cleanup({'manifestVersion': version, 'job': 'b' * 64}, self.job)

    def test_interrupted_cleanup_resumes(self):
        nfo = self.extra('release.nfo')
        s = self.prepared(nfo=nfo)
        q, t, f = self.fake(s)
        s['status'] = 'cleanup_started'
        r.write(self.base / '_state' / (self.job + '.json'), s)
        (Path(s['path']) / 'original.mkv').unlink()
        r.cleanup(self.base, self.job, True, qbit=q)
        self.assertFalse(Path(s['path']).exists())

    def test_missing_file_before_cleanup_rejected(self):
        s = self.prepared()
        (Path(s['path']) / 'original.mkv').unlink()
        with self.assertRaises(ValueError):
            r.inventory(self.base, s)

    def test_stage_does_not_merge_existing_transit(self):
        s = self.plan()
        Path(s['path']).mkdir()
        (Path(s['path']) / 'old.mkv').write_bytes(b'old')
        with self.assertRaises(ValueError):
            r.stage(self.base, s)
        self.assertEqual([p.name for p in Path(s['path']).iterdir()], ['old.mkv'])

    def test_direct_target_wrong_content_rejected(self):
        s = self.prepared('snk')
        q, t, f = self.fake(s)
        dst = Path(t['content_path'])
        dst.unlink(); dst.write_bytes(b'X' * s['files'][0]['size'])
        with self.assertRaises(ValueError):
            r.cleanup(self.base, self.job, True, qbit=q)
        self.assertTrue(Path(s['path']).exists())

    @unittest.skipIf(os.name == 'nt', 'Windows requires separate symlink privileges; run in Linux container')
    def test_symlink_transit_rejected(self):
        s = self.prepared()
        (Path(s['path']) / 'unexpected').symlink_to(self.movie, target_is_directory=True)
        with self.assertRaises(ValueError):
            r.inventory(self.base, s)

    @unittest.skipIf(os.name == 'nt', 'Windows requires separate symlink privileges; run in Linux container')
    def test_symlink_target_rejected(self):
        s = self.plan()
        (self.upload / 'Release').symlink_to(self.root / 'missing', target_is_directory=True)
        with self.assertRaises(ValueError):
            r.guard(s)


class LogTests(unittest.TestCase):
    def lines(self, messages):
        return [f'time=2026-09-12T10:00:{i:02d}Z level=INFO msg={json.dumps(m, ensure_ascii=False)}\n' for i, m in enumerate(messages)]

    def example(self):
        return ['New Upload: /transit/Release', 'found dupe: name', 'RocketHD: skipped · dupe found', 'Error during upload processing: all tracker uploads failed']

    def test_explicit_dupe(self):
        events, starts = r.dupe_events(self.lines(self.example()))
        self.assertEqual(len(events), 1)
        s = dict(path='/transit/Release', submittedAt='2026-09-12T10:00:00Z', updatedAt='2026-09-12T10:00:01Z')
        self.assertTrue(r.dupe_matches(s, events, starts, r.epoch('2026-09-12T10:01:00Z')))
        self.assertFalse(r.dupe_matches(s, events, starts, r.epoch('2026-09-12T10:00:03Z')))

    def test_missing_start_or_finish(self):
        for messages in (self.example()[1:], self.example()[:-1]):
            self.assertEqual(r.dupe_events(self.lines(messages))[0], [])

    def test_dupe_candidates_not_confirmation(self):
        messages = self.example(); messages[1] = 'Found 13 dupe candidates:'
        self.assertEqual(r.dupe_events(self.lines(messages))[0], [])

    def test_other_error_not_dupe(self):
        messages = self.example(); messages[-1] = 'Error during upload processing: timeout'
        self.assertEqual(r.dupe_events(self.lines(messages))[0], [])

    def test_overlap_rejected(self):
        messages = self.example(); messages.insert(1, 'New Upload: /transit/Other')
        self.assertEqual(r.dupe_events(self.lines(messages))[0], [])

    def test_later_submission_rejected(self):
        messages = self.example() + ['New Upload: /transit/Release']
        events, starts = r.dupe_events(self.lines(messages))
        s = dict(path='/transit/Release', submittedAt='2026-09-12T10:00:00Z', updatedAt='2026-09-12T10:00:01Z')
        self.assertFalse(r.dupe_matches(s, events, starts, r.epoch('2026-09-12T10:01:00Z')))

    def test_truncated_log_rejected(self):
        lines = self.lines(self.example()); lines.insert(2, 'truncated\n')
        self.assertEqual(r.dupe_events(lines)[0], [])

    def test_success_not_dupe(self):
        messages = self.example(); messages[-1] = 'Upload processed successfully'
        self.assertEqual(r.dupe_events(self.lines(messages))[0], [])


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
        events, starts = r.dupe_events(lines)
        state = dict(path=self.path, submittedAt='2026-12-09T10:00:00Z', updatedAt='2026-12-09T10:00:00Z')
        return r.dupe_matches(state, events, starts, r.epoch('2026-12-09T10:01:00Z'))


if __name__ == '__main__':
    unittest.main()

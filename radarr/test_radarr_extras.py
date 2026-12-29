import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import radarr_extras as r

class LooseVideoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.src = root / 'complete' / 'movies'
        self.dst = root / 'movie'
        self.preview = root / 'preview'
        self.manifest = root / 'manifest.json'
        for folder in (self.src / 'Another.Movie', self.dst, self.preview):
            folder.mkdir(parents=True)
        self.original = self.src / 'My.Film.1080p-G.mkv'
        self.video = self.dst / 'Renamed.mkv'
        self.video.write_bytes(b'video')
        self.event = {'radarr_moviefile_sourcepath': str(self.original),
                      'radarr_download_client_type': 'Usenet Blackhole'}

    def capture(self):
        # The original video has already been moved into the library.
        r.capture(self.src, self.preview, self.manifest, self.video, self.event)
        return json.loads(self.manifest.read_text())

    def test_loose_video_does_not_read_only_nfo_in_neighbour_folder(self):
        other = self.src / 'Another.Movie' / 'release.nfo'
        other.write_bytes(b'wrong')
        (self.dst / 'existing.nfo').write_bytes(b'keep')
        self.event['radarr_release_title'] = 'movies'
        with patch.object(r, 'digest', side_effect=AssertionError('Unexpected file read')):
            result = self.capture()
        self.assertEqual(result['sourceScope'], 'shared')
        self.assertEqual(result['files'], [])
        r.commit(self.preview, self.dst, self.manifest, self.video)
        self.assertEqual({p.name for p in self.dst.iterdir()}, {'Renamed.mkv', 'existing.nfo'})
        self.assertEqual((self.dst / 'existing.nfo').read_bytes(), b'keep')
        self.assertEqual(other.read_bytes(), b'wrong')

    def test_only_exact_nfo_and_matching_subtitles_at_same_level(self):
        wanted = {'My.Film.1080p-G.NFO', 'My.Film.1080p-G.de.forced.srt',
                  'My.Film.1080p-G.idx', 'My.Film.1080p-G.sub', 'My.Film.1080p-G.IFO',
                  'My.Film.1080p-G.de.sup'}
        for name in wanted | {'My.Film.1080p-G.2.nfo', 'My.Film.1080p-G.2.srt',
                              'another.ifo', 'another.sup', 'Another.Movie/My.Film.1080p-G.ifo',
                              'Renamed.nfo', 'another.nfo', 'another.idx', 'Another.Movie/My.Film.1080p-G.nfo'}:
            (self.src / name).write_bytes(b'contents')
        result = self.capture()
        self.assertEqual({Path(item['path']).name for item in result['files']}, wanted)
        r.commit(self.preview, self.dst, self.manifest, self.video)
        self.assertEqual({p.name for p in self.dst.iterdir()}, wanted | {'Renamed.mkv'})

    def test_unconfirmed_folder_and_subtitle_only_preserve_old_nfo(self):
        self.src = self.src / 'Another.Movie'
        self.event['radarr_moviefile_sourcepath'] = str(self.src / 'Film.mp4')
        self.event['radarr_download_client_type'] = 'SABnzbd'
        (self.src / 'Film.en.srt').write_bytes(b'English')
        (self.src / 'Foreign.nfo').write_bytes(b'foreign')
        (self.dst / 'old.nfo').write_bytes(b'old')
        self.assertEqual(self.capture()['sourceScope'], 'unknown')
        r.commit(self.preview, self.dst, self.manifest, self.video)
        self.assertEqual((self.dst / 'old.nfo').read_bytes(), b'old')
        self.assertTrue((self.dst / 'Film.en.srt').is_file())
        self.assertFalse((self.dst / 'Foreign.nfo').exists())

    def test_confirmed_release_preserves_short_names_and_subdirectories(self):
        self.src = self.src / 'Another.Movie'
        self.event.update(radarr_moviefile_sourcepath=str(self.src / 'short.mkv'),
                          radarr_moviefile_scenename='another.movie')
        (self.src / 'short-release.nfo').write_bytes(b'original')
        (self.src / 'Subs').mkdir()
        (self.src / 'Subs' / 'de.srt').write_bytes(b'sub')
        self.assertEqual(self.capture()['sourceScope'], 'release')
        self.assertEqual((self.preview / 'Subs' / 'de.srt').read_bytes(), b'sub')
        self.assertEqual((self.preview / 'short-release.nfo').read_bytes(), b'original')

    def test_configured_blackhole_root_overrides_title_but_its_child_is_a_release(self):
        incoming = self.src / 'incoming'
        incoming.mkdir()
        self.event.update(RADARR_BLACKHOLE_BASE=str(incoming), radarr_release_title='incoming',
                          radarr_moviefile_sourcepath=str(incoming / 'file.mkv'))
        self.assertEqual(r.source_scope(incoming, self.event), 'shared')
        self.event['radarr_moviefile_sourcepath'] = str(incoming / 'Release' / 'short.mkv')
        self.assertEqual(r.source_scope(incoming / 'Release', self.event), 'release')

    def test_original_must_belong_to_source(self):
        for name in ('', 'relative.mkv', str(self.dst / 'video.mkv'), str(self.src / 'bad.nfo')):
            with self.subTest(name=name), self.assertRaises(ValueError):
                r.source_scope(self.src, {'radarr_moviefile_sourcepath': name})

class ExtrasTests(unittest.TestCase):
    def test_upgrade_and_no_old_subtitles_in_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); src=base/'download'; dst=base/'movie'
            src.mkdir(); dst.mkdir(); manifest=base/'manifest.json'
            (dst/'wvf.nfo').write_text('old')
            (dst/'old.srt').write_text('old sub')
            (src/'warezcx.nfo').write_text('new')
            (src/'Subs').mkdir(); (src/'Subs'/'de.srt').write_text('new sub')
            r.sync(src,dst,manifest)
            self.assertFalse((dst/'wvf.nfo').exists())
            self.assertEqual((dst/'warezcx.nfo').read_text(),'new')
            self.assertTrue((dst/'old.srt').exists())
            files=json.loads(manifest.read_text())['files']
            self.assertEqual({Path(x['path']).relative_to(dst).as_posix() for x in files}, {'warezcx.nfo','Subs/de.srt'})
            r.sync(src,dst,manifest)

    def test_same_name_nfo_and_empty_download(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); src=base/'src'; dst=base/'dst'; src.mkdir(); dst.mkdir()
            (dst/'release.nfo').write_text('old'); (src/'release.nfo').write_text('new')
            r.sync(src,dst,base/'manifest')
            self.assertEqual((dst/'release.nfo').read_text(),'new')
            (src/'release.nfo').unlink()
            r.sync(src,dst,base/'manifest')
            self.assertFalse((dst/'release.nfo').exists())

    def test_missing_source_and_conflict_preserve_old_nfo(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); src=base/'src'; dst=base/'dst'; dst.mkdir()
            (dst/'old.nfo').write_text('old')
            with self.assertRaises(ValueError): r.sync(src,dst,base/'manifest')
            self.assertTrue((dst/'old.nfo').exists())
            src.mkdir(); (src/'sub.srt').write_text('new'); (dst/'sub.srt').write_text('old')
            with self.assertRaises(ValueError): r.sync(src,dst,base/'manifest')
            self.assertTrue((dst/'old.nfo').exists())

if __name__ == '__main__': unittest.main()

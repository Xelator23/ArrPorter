"""Offline source configuration tests. All jobs and configuration files are local fixtures."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ui_sources as ui


JD = {'name': 'OCH', 'kind': 'client', 'match': 'JDownloader'}
FTP = {'name': 'FTP', 'kind': 'client', 'match': 'FTP Eingang'}
TYPE = {'name': 'Andere Ordner', 'kind': 'type', 'match': 'Usenet Blackhole'}


class SourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.path = self.root / 'sources.json'

    def test_multiple_blackholes_legacy_and_specific_before_generic(self):
        jobs = [
            dict(client='JDOWNLOADER', clientType='Usenet Blackhole', source='Blackhole'),
            dict(client='FTP Eingang', clientType='usenet blackhole', source='Blackhole'),
            dict(client='ftp eingang 2', clientType='usenet blackhole', source='Blackhole'),
            dict(source='Blackhole'),
            dict(source='Unbekannt'),
            dict(source='Usenet'),
        ]
        ui.assign(jobs, ui.validate([*ui.DEFAULTS, TYPE, JD, FTP]))
        self.assertEqual([j['sourceIndex'] for j in jobs], [5, 6, 4, 2, 3, 1])
        ui.assign(jobs, [dict(JD, name='Mein Download')])
        self.assertEqual([j['sourceIndex'] for j in jobs], [0, -1, -1, -1, -1, -1])
        ui.assign(jobs, [])
        self.assertTrue(all(j['sourceIndex'] == -1 for j in jobs))
        self.assertEqual(jobs[0]['source'], 'Blackhole')
        self.assertEqual(jobs[0]['client'], 'JDOWNLOADER')

    def test_legacy_types_only_match_the_same_application_without_overriding_rules(self):
        rules = [dict(kind='client', name=app, match=app) for app in ('qBittorrent', 'SABnzbd', 'NZBGet')]
        jobs = [dict(clientType='qbittorrent', source='Torrent'),
                dict(clientType='sabnzbd', source='Usenet', client=''),
                dict(clientType='NZBGET', source='Usenet'),
                dict(clientType='usenet blackhole', source='Blackhole'),
                dict(clientType='SABnzbd', client='SAB Büro', source='Usenet'),
                dict(source='Usenet'), dict(clientType='qbittorrent', source='Blackhole')]
        ui.assign(jobs, rules + [JD, FTP])
        self.assertEqual([j['sourceIndex'] for j in jobs], [0, 1, 2, -1, -1, -1, -1])
        self.assertTrue(all(j.get('sourceViaType') for j in jobs[:3]))
        self.assertEqual(jobs[1]['client'], '')
        ui.assign(jobs, rules + [dict(TYPE, match='sabnzbd'), *ui.DEFAULTS])
        self.assertEqual([j['sourceIndex'] for j in jobs], [4, 3, 5, 6, 3, 5, 6])
        self.assertFalse(any(j.get('sourceViaType') for j in jobs))

    def test_defaults_are_read_only_until_first_save(self):
        current = ui.read_sources(self.root)
        self.assertEqual(current['items'], current['defaults'])
        self.assertEqual([row['name'] for row in current['items']], ['Torrent','Usenet','Blackhole','Sonstige'])
        self.assertFalse(self.path.exists())
        self.path.write_text(json.dumps({'schema': 1, 'items': []}))
        self.assertEqual(ui.read_sources(self.root)['items'], [])

    def test_invalid_assignments(self):
        for bad in [None, {}, [JD, dict(JD, name='Other', match='jdownloader')],
                    [JD, dict(FTP, name='och')], [dict(FTP, name='Ohne Zuordnung')],
                    [dict(FTP, kind='group', match='ftp')], [dict(FTP, kind='url')],
                    [dict(FTP, name='a' * 49)], [dict(FTP, match='a' * 81)],
                    [dict(FTP, name='')], [dict(FTP, match='')], [dict(FTP, match='/tmp/data')],
                    [dict(FTP, name='<script>')], [dict(FTP, name='a\nb')], [dict(FTP, match=None)],
                    [dict(FTP, name=' a')], [dict(FTP, key='extra')], [dict(FTP, name=[])],
                    [dict(FTP, name=str(i), match=str(i)) for i in range(33)]]:
            with self.subTest(bad=bad), self.assertRaises(ui.SourceError):
                ui.validate(bad)
        self.assertEqual(len(ui.validate([dict(FTP, name=str(i), match=str(i)) for i in range(32)])), 32)

    def test_bad_config_is_not_returned_or_overwritten(self):
        for value in (b'private', b'{"schema":2,"items":[]}', b'{"schema":1,"items":[{"url":"private"}]}',
                      b'private' * 6000):
            self.path.write_bytes(value)
            state = ui.read_sources(self.root)
            self.assertFalse(state['editable'])
            self.assertNotIn('private', json.dumps(state))
            with self.assertRaises(ValueError):
                ui.save_sources(self.root, state['version'], [FTP])
            self.assertEqual(self.path.read_bytes(), value)

    @unittest.skipUnless(os.name == 'posix', 'Linux file locks and permissions')
    def test_save_rename_remove_and_restore_without_touching_secrets(self):
        conf = self.root / 'arrporter.conf'
        conf.write_bytes(b'API_KEY=private')
        for items in ([JD, FTP], [dict(JD, name='Übergabe 1'), FTP], [FTP], [], ui.DEFAULTS):
            previous = ui.read_sources(self.root)
            self.assertTrue(previous['editable'])
            ui.save_sources(self.root, previous['version'], items)
            self.assertEqual(ui.read_sources(self.root)['items'], items)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ui.SourceError):
                ui.save_sources(self.root, previous['version'], [TYPE])
        self.assertEqual(conf.read_bytes(), b'API_KEY=private')
        backups = self.root / '.backups'
        self.assertEqual(set(self.root.iterdir()), {conf, self.path, backups})
        copies = list(backups.glob('sources.json.*.bak'))
        self.assertEqual(len(copies), 4)
        for copy in copies:
            self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(b'private', copy.read_bytes())

    @unittest.skipUnless(os.name == 'posix', 'Linux mounts and file locks')
    def test_mounted_config_and_conflicting_updates(self):
        import fcntl
        config = self.root / 'config'
        config.mkdir()
        (self.root / 'arrporter.conf').symlink_to('config/arrporter.conf')
        version = ui.read_sources(self.root)['version']
        ui.save_sources(self.root, version, [FTP])
        self.assertFalse(self.path.exists())
        target = config / 'sources.json'
        self.assertTrue(target.is_file())
        original = target.read_bytes()
        version = ui.read_sources(self.root)['version']
        fd = os.open(config, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(ValueError):
                ui.save_sources(self.root, version, [TYPE])
        finally:
            os.close(fd)
        with patch.object(os, 'replace', side_effect=OSError('private')), self.assertRaises(ui.SourceError):
            ui.save_sources(self.root, version, [TYPE])
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(set(config.iterdir()), {target, config / '.backups'})
        copy, = (config / '.backups').glob('sources.json.*.bak')
        self.assertEqual(copy.read_bytes(), original)
        def change(_):
            target.write_bytes(original + b' ')
        with patch.object(os, 'fsync', side_effect=change), self.assertRaises(ui.SourceError):
            ui.save_sources(self.root, version, [TYPE])
        self.assertEqual(target.read_bytes(), original + b' ')

    @unittest.skipUnless(os.name == 'posix', 'Linux hardlinks, symlinks and permissions')
    def test_no_link_or_readonly_overwrite(self):
        other = self.root / 'private'
        other.write_text('{"schema":1,"items":[]}')
        for link in (os.link, os.symlink):
            link(other, self.path)
            self.assertFalse(ui.read_sources(self.root)['editable'])
            with self.assertRaises(ui.SourceError):
                ui.save_sources(self.root, 'new', [JD])
            self.path.unlink()
        self.assertEqual(other.read_text(), '{"schema":1,"items":[]}')
        other.rename(self.path)
        self.path.chmod(0o400)
        state = ui.read_sources(self.root)
        self.assertFalse(state['editable'])
        with self.assertRaises(ui.SourceError):
            ui.save_sources(self.root, state['version'], [JD])

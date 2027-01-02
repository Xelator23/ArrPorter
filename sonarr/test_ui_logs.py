"""Offline job-log privacy, bounded reads and Linux filesystem checks."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ui_logs as logs


JOB = 'a' * 64
NOW = '2026-03-10T11:40:00Z '
START = NOW + 'START: Modus=false (true=Test), Job=' + JOB
END = NOW + 'ERROR: Abbruch in Zeile 239.'


def transcript(data):
    with tempfile.TemporaryFile() as stream:
        size = stream.write(data)
        stream.seek(0)
        rows, truncated = logs._window(stream.fileno(), size)
    return logs._format(rows, truncated, JOB)


class TranscriptTests(unittest.TestCase):
    def test_nfo_failure_shows_reason_without_paths(self):
        prefix = NOW + 'NFO-Prüfung angehalten: '
        stale = prefix + 'Folge 4: keine Meldung zur aktuellen Sonarr-Datei-ID.'
        lines = [stale, prefix + 'Namenskonflikt im Serienordner: private.nfo',
                 prefix + 'Hardlink nicht möglich: /private/path', prefix + 'private details']
        output = transcript('\n'.join(lines).encode())['lines']
        self.assertEqual(output[0], stale)
        self.assertIn('anderem Inhalt', output[1])
        self.assertIn('Dateisystem', output[2])
        self.assertNotIn('private', str(output))

    def test_ignored_nfo_counts_hide_unexpected_text(self):
        lines = [
            NOW + 'Ignoriert. NFOs: 24 verlinkt, 0 bereits vorhanden.',
            NOW + 'Ignoriert. NFOs: 0 geplant, 24 bereits vorhanden. Probelauf.',
            NOW + 'Ignoriert. NFOs: Keine passenden Sicherungen gefunden.',
            NOW + 'Ignoriert. NFOs: Verknüpfung fehlgeschlagen. Auftragsprotokoll prüfen.',
        ]
        result = transcript('\n'.join(lines + [line + ' private.nfo' for line in lines]).encode())
        self.assertEqual(result['lines'], lines + [NOW + logs.HIDDEN] * len(lines))
        self.assertTrue(result['redacted'])

    def test_release_lookup_and_previous_submission_diagnostics(self):
        for line in ('Blackhole: Release ermittelt über srrDB-CRC32.',
                     'Blackhole: Release ermittelt über Downloadordner.',
                     'ERROR: Blackhole: Offene Übergabe für dieselbe Videodatei.',
                     'ERROR: srrDB: Mehrere Releases mit gleicher MKV-Größe und CRC32.'):
            self.assertEqual(logs._public(line, JOB), line)
            self.assertNotIn('private', logs._public(line + ' /private/movie', JOB))

    def test_radarr_import(self):
        lines = [
            START, NOW + 'Quelle: blackhole; Client-Typ: usenet blackhole',
            NOW + 'Client-Name: Büro [B] & OCH', 'Extras: 3 aktuelle Dateien übernommen.',
            'xREL: HTTP 403 bei api.xrel.to. Wechsel zu api-alternate.xrel.top.',
            'srrDB OK: Test.2026-G, 4 Dateinamen, Pfade und CRC32-Prüfsummen stimmen überein.',
            NOW + 'Prüfung OK: Release=Test; Video=/private path/Film.mkv; Kategorie=null; NFO=true',
            NOW + 'Transit: directory; Pfad=/private path/Film',
            NOW + 'HTTP 200: Übergabe beantwortet. Verarbeitung NICHT bestätigt; Transit bleibt erhalten.',
            NOW + 'Status: /private path/status.json',
        ]
        result = transcript(('\n'.join(lines) + '\n').encode())
        self.assertTrue(result['redacted'])
        self.assertFalse(result['truncated'])
        public = result['lines']
        self.assertEqual(public[:4], lines[:4])
        self.assertIn('HTTP 403', public[4])
        self.assertIn('4 Dateinamen', public[5])
        self.assertIn('Transit: directory', public[7])
        self.assertEqual(public[8], lines[8])
        self.assertNotIn('private', str(result))
        self.assertNotIn('xrel.to', str(result))

    def test_sonarr_preserves_status_and_filter_reason(self):
        lines = [
            NOW + 'GRAB gespeichert: ' + JOB,
            NOW + 'Zusatzzeile aus fremdem Programm',
            NOW + 'PLAN OK: SeasonPack; 12 Videos; 1 Extras; Job=' + JOB + '; Path=/secret',
            NOW + 'ERROR: FILTER: Gesperrter tag: COMPLETE',
            NOW + 'QUEUED: Ein Auftrag an upPollo übergeben. Transit bleibt bis zum geprüften Cleanup erhalten. Job=' + JOB,
        ]
        result = transcript('\r\n'.join(lines).encode())
        public = result['lines']
        self.assertEqual(public[0], lines[0])
        self.assertEqual(public[1], NOW + logs.HIDDEN)
        self.assertIn('12 Videos; 1 Extras', public[2])
        self.assertNotIn('secret', str(result))
        self.assertEqual(public[3:], lines[3:])

    def test_local_subtitle_warning_and_private_errors(self):
        warning = ('srrDB WARNUNG: Untertitel nur lokal geprüft. Originalnamen und CRC32 sind '
                   'nicht vollständig durch srrDB bestätigt.')
        for prefix in ('', NOW):
            line = prefix + warning
            self.assertEqual(transcript(line.encode()), dict(lines=[line], redacted=False, truncated=False))
            counts = prefix + 'srrDB: Dateien mit bestätigter CRC32: 2. Nur lokal geprüfte Untertiteldateien: 2.'
            self.assertEqual(transcript(counts.encode())['lines'], [counts])
            local = prefix + 'ERROR: srrDB: Lokale Untertitelprüfung fehlgeschlagen: '
            rows = [line + ' /private', local + 'ungültige Datei /private/sub.idx.',
                    prefix + 'ERROR: srrDB: Untertitel unter /private angekündigt, lokal fehlen passende Untertitel.']
            result = transcript('\n'.join(rows).encode())
            self.assertTrue(result['redacted'])
            self.assertNotIn('private', str(result))
            self.assertEqual(result['lines'][1], local + logs.HIDDEN)
            self.assertIn('lokal fehlen passende Untertitel.', result['lines'][2])

    def test_nfo_reuse_and_recovery_hide_private_paths(self):
        summary = 'srrDB: 2 lokale NFO-Dateien geprüft, ein Original geplant.'
        rows = [NOW + 'srrDB: Lokale NFO bestätigt, kein Download erforderlich: /private/test.nfo (CRC32 ABCD0001).',
                summary, 'ERROR: srrDB: NFO-Wiederherstellung unvollständig. Sicherung unter /private/path']
        public = transcript('\n'.join(rows).encode())['lines']
        self.assertIn('kein Download erforderlich', public[0])
        self.assertEqual(public[1], summary)
        self.assertIn('Sicherung', public[2])
        self.assertNotIn('private', str(public))

    def test_srrdb_transit_case_confirmation_hides_the_raw_name(self):
        body = 'srrDB: Schreibweise für den Transitordner bestätigt: "private-name".'
        public = transcript((NOW + body).encode())['lines']
        self.assertIn('Schreibweise für den Transitordner bestätigt', public[0])
        self.assertNotIn('private', public[0])

    def test_srrdb_job_log_explains_the_conflict_without_paths(self):
        prefix = 'ERROR: srrDB: Mehrdeutige NFO-Zuordnung unter '
        rows = [prefix + '..', NOW + prefix + '/private.',
                prefix + '.. Kandidaten: {"names":["movie.nfo","movie(1).nfo"],"identical":true}',
                'ERROR: srrDB: Abruf von https://private.invalid/token fehlgeschlagen (Versuch 1/2): HTTP Error 403: private.',
                'ERROR: srrDB: fehlt: /private/movie.mkv. Keine Übergabe an upPollo.']
        public = transcript('\n'.join(rows).encode())['lines']
        self.assertEqual(len(public), len(rows))
        self.assertIn('Hauptordner', public[0])
        self.assertIn('Unterordner', public[1])
        self.assertIn('movie(1).nfo', public[2])
        self.assertIn('denselben Inhalt', public[2])
        self.assertIn('HTTP 403', public[3])
        self.assertNotIn('private', str(public))
        self.assertNotIn('movie.mkv', str(public))

    def test_no_raw_diagnostics_credentials_or_controls(self):
        rows = [
            'ERROR: HTTP 401 response: private', 'curl: (6) Could not resolve host: private',
            'ERROR: Invalid header value b"private"', 'Authorization: Basic cHJpdmF0ZQ==',
            'DEBUG: FTP://user:private@host/', 'ERROR: srrDB: Abruf von https://private.invalid/key',
            'Client-Name: Bearer private', 'Client-Name: ftp://private', 'Client-Name: 192.168.10.1',
            'SKIP: Gesperrte Gruppe: API-Key private', 'ERROR: qBittorrent cookie SID=private',
            'WARNING: password private', 'ERROR: secret=private', 'ERROR: token private',
            'ERROR: {"password":"private"}', r'ERROR: C:\Users\private\AppData',
            'ERROR: /data/private/Film 1.mkv', 'ERROR: [fe80::1]', 'ERROR: 203.0.113.8',
            'Client-Name: private\x00', 'ERROR: \x1b[31mprivate', 'ERROR: private\u202e',
        ]
        data = ('\n'.join(rows) + '\n').encode() + b'ERROR: \xffprivate\n'
        result = transcript(data)
        self.assertTrue(result['redacted'])
        body = json.dumps(result)
        for word in ('private', 'cHJpdmF0ZQ', 'SID', 'token', 'secret', '192.168', 'fe80', '203.0.113'):
            self.assertNotIn(word, body)
        self.assertIn('HTTP 401', body)

    def test_empty_short_and_oversized(self):
        self.assertEqual(transcript(b''), dict(lines=[], redacted=False, truncated=False))
        self.assertEqual(transcript(END.encode()), dict(lines=[END], redacted=False, truncated=False))
        self.assertEqual(transcript(b'x' * (logs.MAX_LINE + 1))['lines'], [logs.HIDDEN])
        for count in (300, 18000):
            data = (START + '\n' + ('Extras: 2 aktuelle Dateien übernommen.\n' * count) + END).encode()
            result = transcript(data)
            self.assertTrue(result['truncated'])
            self.assertFalse(result['redacted'])
            self.assertEqual(len(result['lines']), logs.MAX_LINES)
            self.assertEqual((result['lines'][0], result['lines'][-1]), (START, END))

    def test_never_return_partial_lines_at_a_tail_cut(self):
        data = (START + '\n' + 'x' * 125000 + END + '\n' + START).encode()
        with patch.object(logs.os, 'read', wraps=os.read) as read:
            result = transcript(data)
        self.assertLessEqual(sum(call.args[1] for call in read.call_args_list), logs.HEAD + logs.TAIL + 1)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['lines'], [START, START])


@unittest.skipUnless(hasattr(os, 'O_PATH'), 'Linux openat')
class LogPathTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base = self.root / 'sonarr'
        self.logs = self.base / '_logs'
        self.logs.mkdir(parents=True)
        self.log = self.logs / (JOB + '.log')
        self.bases = {'sonarr': self.base}

    def reject(self, service='sonarr', job=JOB):
        with self.assertRaises(FileNotFoundError) as failed:
            logs.read_log(self.bases, service, job)
        self.assertIsNone(failed.exception.filename)
        self.assertEqual(str(failed.exception), 'Auftragsprotokoll nicht verfügbar.')

    def test_scope_and_names(self):
        self.reject()
        self.log.write_text(START + '\n', encoding='utf-8')
        self.assertEqual(logs.read_log(self.bases, 'sonarr', JOB)['lines'], [START])
        self.bases['radarr'] = self.root / 'radarr'
        (self.bases['radarr'] / '_logs').mkdir(parents=True)
        (self.bases['radarr'] / '_logs' / self.log.name).write_text(END, encoding='utf-8')
        self.assertEqual(logs.read_log(self.bases, 'radarr', JOB)['lines'], [END])
        for job in ['../' + JOB, JOB.upper(), JOB + '\n', 'cleanup', 'f' * 65, JOB + '.log', None, []]:
            self.reject(job=job)
        for service in ('../sonarr', str(self.base), 'unknown', None, []):
            self.reject(service=service)
        self.log.chmod(0)
        self.reject()
        for bad in (Path('/'), Path('.'), self.base / 'other' / '..'):
            self.bases['sonarr'] = bad
            self.reject()

    def test_links_fifo_socket_and_redirected_parents(self):
        import socket
        target = self.root / 'private'
        target.write_text(END, encoding='utf-8')
        for link in (os.symlink, os.link):
            link(target, self.log)
            self.reject()
            self.log.unlink()
        os.mkfifo(self.log)
        self.reject()
        self.log.unlink()
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(self.root / 'socket'))
            (self.root / 'socket').rename(self.log)
            self.reject()
        self.log.unlink()
        self.log.write_text(END, encoding='utf-8')
        moved = self.logs.rename(self.root / 'elsewhere')
        self.logs.symlink_to(moved, target_is_directory=True)
        self.reject()
        self.logs.unlink()
        moved.rename(self.logs)
        (self.root / 'redirect').symlink_to(self.root, target_is_directory=True)
        self.bases['sonarr'] = self.root / 'redirect' / 'sonarr'
        self.reject()

    def test_reject_replacement_between_open_and_return(self):
        self.log.write_text(START, encoding='utf-8')
        original = logs._window

        def swapped(fd, size):
            data = original(fd, size)
            self.log.rename(self.root / 'old')
            self.log.write_text(END, encoding='utf-8')
            return data

        with patch.object(logs, '_window', swapped):
            self.reject()

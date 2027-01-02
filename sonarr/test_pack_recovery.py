from argparse import Namespace
import contextlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import pack_recovery as recovery
import recovery_mode
import sonarr_uppollo as api
import test_pack_verify as fixtures


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        # Exercise the real validation, filter, plan, hardlink and state code.
        fx = self.fx = fixtures.VerifyTests()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.spool = fx.spool
        self.job = fx.spool.name
        self.base = fx.spool.parents[1]
        self.latest = fx.spool / 'latest-event.json'
        self.report = fx.spool / 'recovery.json'
        self.dest = self.base / fx.root.name
        self.state = self.base / '_state' / (self.job + '.json')
        for d in ('_state', '_logs', 'upload'):
            (self.base / d).mkdir()
        self.config = dict(fx.config, CLIENT_UPLOAD_BASE=str(self.base / 'upload'), DRY_RUN='false',
                           XREL_CHECK='false', API_KEY='fake', UPPOLLO_URL='https://upload.invalid',
                           FILTERS_JSON='[["resolution","1080p","true"]]')
        self.old()
        self.posts = []
        self.queue = []

        def http(url, payload=None, headers=None):
            if payload is not None:
                self.assertEqual(self.config['UPPOLLO_URL'], url)
                self.posts.append(payload)
                return {'status': 'queued'}
            if '/queue?' in url:
                return {'totalRecords': len(self.queue), 'records': self.queue}
            return fx.sonarr_get(url, headers=headers)

        fx.get.side_effect = http
        self.srr = self.enterContext(patch.object(api, 'check_srrdb', return_value=('fixture', {})))
        self.xrel = self.enterContext(patch.object(api, 'check_xrel', return_value=('fixture', {})))
        self.enterContext(patch.object(api, 'LOG_PATH', None))
        self.enterContext(patch.object(recovery_mode, 'CONF', self.base / 'arrporter.conf'))
        if os.name == 'nt':
            self.enterContext(patch.object(api, 'lock', lambda path: contextlib.nullcontext()))

    def old(self):
        stamp = time.time() - 700
        os.utime(self.latest, (stamp, stamp))

    def action(self, name):
        target = self.job if name in ('dry-run', 'apply', 'ignore', 'nfos', 'restore') else None
        return recovery.execute(self.config, name, target, api)

    def enroll(self):
        self.config['SONARR_PACK_RECOVERY'] = 'auto'
        self.latest.unlink()
        for p in self.spool.glob('import-*.json'):
            p.unlink()
        recovery.note_event(self.config, self.spool, self.fx.events[0], Namespace(dry_run=False), api)
        self.fx.save()
        self.old()

    def test_manual_default_list_dry_run_apply_and_late_import(self):
        original = self.latest.read_bytes()
        self.action('scan')
        listing = self.action('list')
        self.assertEqual(listing['mode'], 'manual')
        self.assertEqual(listing['jobs'][0]['status'], 'ready')
        self.assertNotIn('fake', json.dumps(listing))
        self.assertEqual(self.action('dry-run')['status'], 'tested')
        self.assertFalse(self.posts or self.dest.exists() or self.state.exists())
        self.assertEqual(self.latest.read_bytes(), original)
        self.assertTrue((self.spool / 'recovery-plan.json').exists())
        self.assertFalse((self.spool / 'plan.json').exists())
        self.assertEqual(self.action('apply')['status'], 'queued')
        self.assertEqual(self.xrel.call_count, 2)
        self.assertEqual(self.srr.call_count, 2)
        self.assertEqual(len(list(self.dest.rglob('*.mkv'))), 13)
        self.assertEqual(recovery.read(self.state)['status'], 'accepted_unverified')
        self.assertEqual(self.latest.read_bytes(), original)
        with self.assertRaises(ValueError):
            self.action('apply')
        event, _ = self.fx.verify()
        with patch.object(api, 'history', side_effect=AssertionError('second import')):
            api.run(self.config, event, Namespace(dry_run=False, check=False))
        self.action('scan')
        self.assertEqual(len(self.posts), 1)
        api.write_json(self.state, dict(status='cleaned'))
        self.assertIn('bereinigt', self.action('list')['jobs'][0]['message'])

    def test_manual_to_auto_no_backfill_or_refresh_post(self):
        self.config['SONARR_PACK_RECOVERY'] = 'auto'
        self.action('scan')
        self.assertFalse(recovery.read(self.report)['autoEligible'])
        self.assertFalse(self.posts)
        self.enroll()
        self.action('refresh')
        self.assertFalse(self.posts)

    def test_auto_wait_then_submit_once(self):
        self.enroll()
        self.latest.touch()
        self.action('scan')
        self.assertEqual(recovery.read(self.report)['status'], 'waiting')
        self.assertFalse(self.posts)
        self.old()
        self.queue = [dict(downloadId='download', seriesId=7, status='downloading')]
        self.action('scan')
        self.assertFalse(self.posts)
        self.queue = [dict(downloadId='download', seriesId=7, status='completed',
                           trackedDownloadState='importBlocked', outputPath=str(self.fx.root))]
        self.action('scan')
        self.action('scan')
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(recovery.read(self.report)['status'], 'queued')

    def test_ignored_job_stays_manual_after_restore(self):
        self.enroll()
        self.action('ignore')
        self.action('scan')
        with self.assertRaisesRegex(ValueError, 'aktivieren'):
            self.action('apply')
        self.assertEqual(self.action('restore')['status'], 'waiting')
        self.action('scan')
        self.assertEqual(recovery.read(self.report)['status'], 'ready')
        event, _ = self.fx.verify()
        with patch.dict(self.config, SONARR_PACK_RECOVERY='manual'), patch('auto_cleanup.start', return_value='test'):
            api.run(self.config, event, Namespace(dry_run=False, check=False))
            self.assertEqual(self.action('dry-run')['status'], 'tested')
            api.run(self.config, event, Namespace(dry_run=False, check=False))
        self.assertFalse(self.posts)
        self.assertEqual(self.action('apply')['status'], 'queued')
        self.assertEqual(len(self.posts), 1)

    def test_flat_name_conflict_leaves_pack_available_for_manual_review(self):
        self.nfo(0, 'episode.nfo')
        self.nfo(1, 'Episode.NFO')
        api.capture_extras(self.fx.root, self.fx.extras)
        with self.assertRaisesRegex(ValueError, 'demselben Zielnamen'):
            self.action('apply')
        self.assertEqual(self.action('list')['jobs'][0]['status'], 'blocked')
        self.assertFalse(self.posts or self.state.exists() or self.dest.exists())
        self.assertFalse(list(self.fx.dest.rglob('*.nfo')))

    def nfo(self, index, name=None):
        src = Path(self.fx.events[index]['sonarr_episodefile_sourcepath'])
        path = src.with_name(name) if name else src.with_suffix('.nfo')
        path.write_text(f'Original NFO {index}')
        return path

    def test_ignore_links_flat_nfos_after_download_disappears_then_restore_submits_once(self):
        fx = self.fx
        for i in range(13, 24):
            folder = fx.root / f'Example.S01E{i+1:02}'
            folder.mkdir()
            src = folder / (folder.name.lower() + '.mkv')
            dst = fx.dest / f'Episode {i+1}.mkv'
            dst.write_bytes(b'video')
            fx.events.append(dict(fx.events[0], sonarr_episodefile_sourcefolder=str(folder),
                                  sonarr_episodefile_sourcepath=str(src), sonarr_episodefile_path=str(dst),
                                  sonarr_episodefile_episodeids=str(301+i), sonarr_episodefile_id=str(101+i),
                                  sonarr_episodefile_episodenumbers=str(1+i)))
            fx.episodes.append(dict(fx.episodes[0], id=301+i, episodeNumber=i+1, episodeFileId=101+i))
            fx.history.append(dict(fx.history[0], episodeId=301+i,
                                   data=dict(droppedPath=str(src), importedPath=str(dst))))
        fx.save()
        self.old()
        for index in range(24):
            self.nfo(index)
        api.capture_extras(fx.root, fx.extras)
        files = api.capture_records(fx.root, fx.extras)
        shutil.rmtree(fx.root)
        event, _ = fx.verify()
        latest = self.latest.read_bytes()
        report = self.action('ignore')
        self.assertEqual(report['message'], 'Ignoriert. NFOs: 24 verlinkt, 0 bereits vorhanden.')
        self.assertFalse(report['autoEligible'])
        self.assertEqual(len(list(fx.dest.glob('*.nfo'))), 24)
        for original, snapshot, _ in files:
            self.assertTrue((fx.dest / original.name).samefile(snapshot))
        api.run(self.config, event, Namespace(dry_run=False, check=False))
        self.assertEqual(self.latest.read_bytes(), latest)
        self.assertFalse((self.spool / 'completion-seen.json').exists())
        self.assertEqual(self.action('list')['jobs'][0]['status'], 'ignored')
        self.assertIn('0 verlinkt, 24 bereits vorhanden', self.action('nfos')['message'])
        self.assertFalse(self.posts or self.dest.exists() or self.state.exists())
        self.srr.assert_not_called()
        self.xrel.assert_not_called()
        self.action('restore')
        self.assertEqual(self.action('dry-run')['status'], 'tested')
        self.assertFalse(self.posts)
        self.assertEqual(self.action('apply')['status'], 'queued')
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(len(list(fx.dest.rglob('*.nfo'))), 24)
        for original, snapshot, _ in files:
            self.assertTrue((self.dest / original.relative_to(fx.root)).samefile(snapshot))

    def test_old_ignored_partial_pack_can_retry_from_episode_captures_only(self):
        fx = self.fx
        fx.history.clear()
        fx.episodes.append(dict(fx.episodes[0], id=314, episodeNumber=14, hasFile=False))
        src = self.nfo(0, 'example.e001.NFO')
        src.with_suffix('.sub').write_bytes(b'Subs')
        self.nfo(1).write_bytes(b'')
        api.capture_marker(fx.root, fx.extras).unlink()
        api.capture_extras(src.parent, fx.extras)
        src.with_suffix('.sub').write_bytes(b'changed after capture')
        with self.assertRaisesRegex(ValueError, 'nicht ignoriert'):
            self.action('nfos')
        api.write_json(self.report, dict(job=self.job, status='ignored', autoEligible=False))
        self.action('scan')
        with patch.dict(self.config, DRY_RUN='true'):
            self.assertEqual(self.action('nfos')['message'],
                             'Ignoriert. NFOs: 1 geplant, 0 bereits vorhanden. Probelauf.')
        self.assertFalse((fx.dest / src.name).exists())
        self.assertEqual(self.action('nfos')['status'], 'ignored')
        self.assertTrue((fx.dest / src.name).samefile(src))
        self.assertFalse(list(fx.dest.rglob('*.sub')) or self.posts or self.state.exists())

    def test_ignore_is_final_even_with_conflict_and_no_partial_links(self):
        self.enroll()
        fx = self.fx
        self.nfo(0)
        bad = self.nfo(1)
        api.capture_extras(fx.root, fx.extras)
        target = fx.dest / bad.name
        target.write_text('Existing file')
        report = self.action('ignore')
        self.assertIn('fehlgeschlagen', report['message'])
        self.action('scan')
        self.assertEqual(self.action('list')['jobs'][0]['status'], 'ignored')
        self.assertEqual(target.read_text(), 'Existing file')
        self.assertFalse((fx.dest / 'video-1.nfo').exists())
        self.assertFalse(self.posts or self.dest.exists() or self.state.exists())
        target.unlink()
        self.assertIn('2 verlinkt', self.action('nfos')['message'])

    def test_ignore_blocks_ambiguous_names_stale_id_and_corrupt_snapshot(self):
        fx = self.fx
        a = self.nfo(0, 'same.nfo')
        b = self.nfo(1, 'Same.NFO')
        for event, path in zip(fx.events, (a, b)):
            event['sonarr_episodefile_sourcepath'] = str(path.with_suffix('.mkv'))
        fx.save()
        api.capture_extras(fx.root, fx.extras)
        self.assertIn('fehlgeschlagen', self.action('ignore')['message'])
        b.unlink()
        api.capture_extras(fx.root, fx.extras)
        with patch.dict(fx.episodes[0], episodeFileId=555):
            self.assertIn('fehlgeschlagen', self.action('nfos')['message'])
        a.write_bytes(b'corrupt')
        self.assertIn('fehlgeschlagen', self.action('nfos')['message'])
        self.assertFalse(list(fx.dest.rglob('*.nfo')) or self.posts)

    def test_ignore_skips_unrelated_folders_and_unusable_nfos(self):
        fx = self.fx
        other = fx.root / 'not-an-episode'
        other.mkdir()
        (other / 'foreign.nfo').write_text('Unrelated')
        (fx.root / 'Foreign.Series.S01E14.nfo').write_text('Unrelated')
        self.nfo(1, 'Other.Show.nfo')
        self.nfo(0).write_bytes(b' ')
        api.capture_extras(fx.root, fx.extras)
        self.assertIn('Keine passenden', self.action('ignore')['message'])
        self.assertFalse(list(fx.dest.rglob('*.nfo')) or self.posts)

    def test_ignored_job_accepts_late_single_but_does_not_post(self):
        fx = self.fx
        last = fx.events.pop()
        (self.spool / 'import-12.json').unlink()
        fx.save()
        self.assertIn('Keine passenden', self.action('ignore')['message'])
        src = Path(last['sonarr_episodefile_sourcepath']).with_suffix('.nfo')
        src.write_text('Late episode')
        last['sonarr_episodefile_sourcefolder'] = str(src.parent)
        with patch.object(api, 'pack_capture_root', return_value=fx.root):
            api.run(self.config, last, Namespace(dry_run=False, check=False))
        self.assertTrue((fx.dest / src.name).samefile(src))
        self.assertFalse(self.posts or self.dest.exists() or self.state.exists())
        self.assertEqual(self.action('list')['jobs'][0]['status'], 'ignored')

    def test_regular_recovery_also_links_flat_without_changing_transit(self):
        src = self.nfo(0)
        api.capture_extras(self.fx.root, self.fx.extras)
        self.assertEqual(self.action('apply')['status'], 'queued')
        self.assertTrue((self.fx.dest / src.name).samefile(src))
        self.assertTrue((self.dest / src.relative_to(self.fx.root)).samefile(src))
        self.assertEqual(len(list(self.fx.dest.rglob('*.nfo'))), 1)

    def test_completion_even_after_later_single_never_recovered(self):
        self.enroll()
        event, _ = self.fx.verify()
        recovery.note_event(self.config, self.spool, event, Namespace(dry_run=False), api)
        self.action('scan')
        self.assertFalse(self.report.exists() or self.posts)

    def test_disabled_dry_run_and_modes(self):
        self.enroll()
        for key, value in (('SONARR_PACK_RECOVERY', 'off'), ('SONARR_EXTRAS_ONLY', 'true'),
                           ('DRY_RUN', 'true')):
            with self.subTest(key=key), patch.dict(self.config, {key: value}):
                self.action('scan')
                with self.assertRaises(ValueError):
                    self.action('apply')
        with patch.dict(self.config, {'SONARR_PACK_RECOVERY': 'unknown'}), self.assertRaises(ValueError):
            self.action('scan')
        with patch.dict(self.config, {'ARRPORTER_EXPECTED_TRANSIT': '/other'}), self.assertRaises(ValueError):
            self.action('scan')
        self.assertFalse(self.report.exists() or self.posts)

    def test_blocked_filter_and_failed_external_check_no_retry(self):
        self.enroll()
        self.config['FILTERS_JSON'] = '[["group","G"]]'
        self.action('scan')
        result = recovery.read(self.report)
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('FILTER', result['message'])
        self.config['FILTERS_JSON'] = '[["resolution","1080p","true"]]'
        self.action('scan')
        self.srr.side_effect = ValueError('srrDB: Fehler https://example.invalid/?password=secret')
        with self.assertRaisesRegex(ValueError, 'srrDB'):
            self.action('apply')
        self.srr.assert_called_once()
        self.assertNotIn('secret', self.report.read_text())
        self.assertFalse(self.posts or self.state.exists())

    def test_new_source_files_do_not_leak_into_recovered_pack(self):
        (self.fx.root / 'foreign.nfo').write_text('unrelated')
        self.action('apply')
        self.assertFalse(list(self.dest.rglob('*.nfo')))

    def test_mismatch_and_wrong_job(self):
        self.enroll()
        self.fx.episodes.pop()
        self.action('scan')
        self.assertEqual(recovery.read(self.report)['status'], 'blocked')
        self.assertFalse(self.posts)
        with self.assertRaises(ValueError):
            recovery.execute(self.config, 'apply', '../' + self.job, api)

    def test_missing_api_key_rejected_before_hardlinks_or_post(self):
        self.config['API_KEY'] = ''
        with self.assertRaisesRegex(ValueError, 'Konfiguration fehlt'):
            self.action('apply')
        self.assertFalse(self.posts or self.dest.exists() or self.state.exists())

    def test_uncertain_post_never_repeated(self):
        def lost(url, payload=None, headers=None):
            if payload:
                self.posts.append(payload)
                raise TimeoutError()
            return self.fx.sonarr_get(url, headers=headers)

        self.fx.get.side_effect = lost
        with self.assertRaisesRegex(ValueError, 'unklar'):
            self.action('apply')
        self.assertEqual(recovery.read(self.state)['status'], 'outcome_unknown')
        self.action('refresh')
        row = self.action('list')['jobs'][0]
        self.assertTrue(row['locked'])
        self.assertEqual(row['status'], 'blocked')
        with self.assertRaises(ValueError):
            self.action('apply')
        self.assertEqual(len(self.posts), 1)


@unittest.skipUnless(os.name == 'posix', 'Configuration changes require Unix ownership and flock')
class ModeTests(unittest.TestCase):
    def test_mode_updates_only_selected_profile_and_keeps_private_backup(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve()
            main = recovery_mode.mode_file(path, 'sonarr')
            main.write_text('SONARR_PACK_RECOVERY=manual\n')
            chosen = path / 'instances/sonarr-anime/settings.conf'
            chosen.parent.mkdir(parents=True)
            original = b'SONARR_PACK_RECOVERY=auto\n'
            chosen.write_bytes(original)
            self.assertEqual(recovery_mode.mode_file(path, 'sonarr-anime'), chosen)
            with patch.object(recovery_mode, 'CONF', chosen):
                recovery_mode.set_mode({'SONARR_PACK_RECOVERY': 'auto'}, 'off')
            self.assertEqual(main.read_text(), 'SONARR_PACK_RECOVERY=manual\n')
            self.assertEqual(chosen.read_text(), 'SONARR_PACK_RECOVERY=off\n')
            backup, = (chosen.parent / '.backups').iterdir()
            self.assertEqual(backup.read_bytes(), original)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.parent.stat().st_mode & 0o777, 0o700)
            for other in ('sonarr-../foreign', 'radarr-anime'):
                with self.assertRaises(ValueError):
                    recovery_mode.mode_file(path, other)
            (path / '.backups').symlink_to(chosen.parent)
            with self.assertRaises(ValueError):
                recovery_mode.backup(main, original)

    def test_preserve_other_settings_and_refuse_ambiguous_values(self):
        with tempfile.TemporaryDirectory() as root:
            conf = Path(root).resolve() / 'arrporter.conf'
            original = "API_KEY='not-a-real-key'\nSONARR_PACK_RECOVERY_DELAY=600\n"
            conf.write_text(original)
            conf.chmod(0o640)
            with patch.object(recovery_mode, 'CONF', conf):
                recovery_mode.set_mode({}, 'off')
                self.assertEqual(conf.read_text(), original + 'SONARR_PACK_RECOVERY=off\n')
                self.assertEqual(conf.stat().st_mode & 0o777, 0o640)
                conf.write_text(original + 'export SONARR_PACK_RECOVERY="manual" # note\n')
                recovery_mode.set_mode({}, 'auto')
                self.assertEqual(conf.read_text(), original + 'export SONARR_PACK_RECOVERY="auto" # note\n')
                for bad in ('manual\nSONARR_PACK_RECOVERY=auto', '$VARIABLE', '$(false)'):
                    conf.write_text(original + 'SONARR_PACK_RECOVERY=' + bad + '\n')
                    self.assertFalse(recovery_mode.editable({}))
                    with self.assertRaises(ValueError):
                        recovery_mode.set_mode({}, 'auto')
                with self.assertRaises(ValueError):
                    recovery_mode.set_mode({}, 'auto; false')


if __name__ == '__main__':
    unittest.main()

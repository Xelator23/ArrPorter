"""Recover missing pack completions. All actions run under Sonarr's existing job lock."""
from argparse import Namespace
import contextlib
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import sys
import time

MODES = ('off', 'manual', 'auto')
JOB = re.compile(r'[0-9a-f]{64}')
REPORT = 'recovery.json'
EPISODE_ACTIONS = ('test-episodes', 'apply-episodes')


def settings(config):
    mode = config.get('SONARR_PACK_RECOVERY', 'manual')
    delay = config.get('SONARR_PACK_RECOVERY_DELAY', '600')
    if mode not in MODES:
        raise ValueError('SONARR_PACK_RECOVERY muss off, manual oder auto sein.')
    if not delay.isdigit() or not 60 <= int(delay) <= 86400:
        raise ValueError('SONARR_PACK_RECOVERY_DELAY muss 60 bis 86400 Sekunden betragen.')
    return mode, int(delay)


def read(path):
    if path.is_symlink() or not path.is_file() or path.resolve() != path:
        raise ValueError('Unsichere oder fehlende Auftragsdatei.')
    obj = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(obj, dict):
        raise ValueError('Ungültige Auftragsdaten.')
    return obj


def note_event(config, spool, event, args, api):
    """Only a genuinely new live pack may opt into automatic submission."""
    previous = spool / 'latest-event.json'
    if event.get('sonarr_episodefile_paths'):
        # A late per-file callback must never turn a completed/filtered job into a recovery.
        if previous.exists():
            api.write_json(spool / 'completion-seen.json', {'at': api.now()})
        return
    if previous.exists() and read(previous).get('sonarr_episodefile_paths'):
        api.write_json(spool / 'completion-seen.json', {'at': api.now()})
    mode, _ = settings(config)
    marker = spool / 'recovery-intake.json'
    live_auto = (mode == 'auto' and config.get('DRY_RUN') == 'false' and not args.dry_run
                 and not getattr(args, 'replay', None))
    if live_auto and not previous.exists() and not marker.exists() and not any(spool.glob('import-*.json')):
        api.write_json(marker, {'job': spool.name, 'auto': True})
    elif marker.exists() and not live_auto:
        api.write_json(marker, {'job': spool.name, 'auto': False})


def safe_error(exc):
    if isinstance(exc, ValueError) and not isinstance(exc, (json.JSONDecodeError, UnicodeError)):
        return re.sub(r'https?://\S+', '[Adresse]', str(exc))[:500]
    return type(exc).__name__ + ' bei der Prüfung. Bitte Sonarr und das Auftragslog prüfen.'


def candidate(spool, base):
    if not JOB.fullmatch(spool.name) or not spool.is_dir() or spool.resolve() != spool:
        return False
    if any(os.path.lexists(p) for p in (base / '_state' / (spool.name + '.json'),
                                      spool / 'completion-seen.json', spool / 'plan.json',
                                      spool / 'library-extras')):
        return False
    latest = spool / 'latest-event.json'
    if not latest.is_file() or not (spool / 'extras').is_dir():
        return False
    event = read(latest)
    if event.get('sonarr_eventtype') != 'Download' or event.get('sonarr_episodefile_paths'):
        return False
    # Ignore ordinary single episodes. Duplicate observations alone do not prove a pack.
    imports = iter(spool.glob('import-*.json'))
    return next(imports, None) is not None and next(imports, None) is not None


def previous_report(spool):
    path = spool / REPORT
    old = read(path) if os.path.lexists(path) else {}
    if old and old.get('job') != spool.name:
        raise ValueError('Falsche Auftrags-ID im Wiederherstellungsstatus.')
    return old


def report_for(spool, api):
    old = previous_report(spool)
    event = read(spool / 'latest-event.json')
    marker = spool / 'recovery-intake.json'
    manual = old.get('manualOnly') is True
    auto = (not manual and marker.is_file() and read(marker) == {'job': spool.name, 'auto': True}
            and old.get('autoEligible', True) is True)
    season = event.get('sonarr_episodefile_seasonnumber') or ''
    return dict(job=spool.name, title=event.get('sonarr_series_title') or 'Serie',
                release=event.get('sonarr_release_title') or '',
                season=int(season) if str(season).isdigit() else None,
                autoEligible=auto, manualOnly=manual, status='waiting', updatedAt=api.now(),
                message='Warte auf On Import Complete.'), old


def still_importing(config, event, api):
    """Wait for active downloads, including stalled or paused transfers."""
    for page in range(1, 101):
        response = api.http_json(config['SONARR_URL'].rstrip('/') +
                                 f'/api/v3/queue?page={page}&pageSize=250',
                                 headers={'X-Api-Key': config['SONARR_API_KEY']})
        for row in response['records']:
            if row.get('downloadId') != event['sonarr_download_id']:
                continue
            if (str(row.get('seriesId')) != event['sonarr_series_id']
                    or row.get('status') != 'completed'
                    or row.get('trackedDownloadState') != 'importBlocked'
                    or row.get('outputPath') != event['sonarr_sourcepath']):
                return True
        if page * 250 >= response['totalRecords']:
            return False
        if not response['records']:
            break
    raise ValueError('Sonarr-Warteschlange unvollständig. Keine automatische Übergabe.')


def link_ignored_nfos(config, spool, report, api, *, dry_run=False):
    """Caller holds the job lock. Persist the opt-out even if a snapshot or Sonarr is unavailable."""
    from pack_verify import ignored_nfo_plan
    path = spool / REPORT
    report.update(autoEligible=False, status='ignored', updatedAt=api.now(), message='Manuell ignoriert.')
    api.write_json(path, report)
    dry_run = dry_run or config.get('DRY_RUN', 'true') != 'false'
    original_log = api.LOG_PATH
    try:
        api.LOG_PATH = spool.parent.parent / '_logs' / (spool.name + '.log')
        if api.LOG_PATH.is_symlink():
            raise ValueError('Auftragslog wird umgeleitet.')
        try:
            dest, files = ignored_nfo_plan(config, spool, api)
            if files:
                count = api.publish(dest, files, dry_run=dry_run)
                action = 'geplant' if dry_run else 'verlinkt'
                detail = f'{count} {action}, {len(files) - count} bereits vorhanden.'
                if dry_run:
                    detail += ' Probelauf.'
            else:
                detail = 'Keine passenden Sicherungen gefunden.'
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, HTTPException, AttributeError) as exc:
            api.log('NFO-Prüfung angehalten: ' + safe_error(exc))
            detail = 'Verknüpfung fehlgeschlagen. Auftragsprotokoll prüfen.'
        report['message'] = 'Ignoriert. NFOs: ' + detail
        api.write_json(path, report)
        api.log(report['message'])
    finally:
        api.LOG_PATH = original_log
    return report


def process(config, base, spool, action, api):
    from pack_verify import reconstruct
    mode, delay = settings(config)
    explicit = action not in ('scan', 'refresh')
    episodes = action in EPISODE_ACTIONS
    job = spool.name
    with api.lock(base / '_state' / (job + '.lock')):
        if not candidate(spool, base):
            if explicit:
                raise ValueError('Kein offener Staffelimport oder Auftrag besitzt bereits einen Status.')
            return None
        report, old = report_for(spool, api)
        previous = old.get('status')
        path = spool / REPORT
        if action in ('restore', 'nfos') and previous != 'ignored':
            raise ValueError('Dieser Auftrag ist nicht ignoriert.')
        if action in ('ignore', 'nfos'):
            return link_ignored_nfos(config, spool, report, api)
        if action == 'restore':
            report.update(autoEligible=False, manualOnly=True, status='waiting',
                          message='Erneut zur manuellen Prüfung vorgemerkt.')
            api.write_json(path, report)
            return report
        if previous == 'ignored':
            if explicit:
                raise ValueError('Auftrag zuerst wieder aktivieren.')
            return None
        if action in ('apply', 'apply-episodes') and config.get('DRY_RUN', 'true') != 'false':
            raise ValueError('SONARR_DRY_RUN ist aktiv. Keine Übergabe möglich.')
        if mode != 'auto' or config.get('DRY_RUN', 'true') != 'false':
            report['autoEligible'] = False
        stamp = (spool / 'latest-event.json').stat().st_mtime_ns
        report['eventVersion'] = str(stamp)
        tested = (previous == 'tested' and old.get('episodeRecovery') is True
                  and old.get('eventVersion') == str(stamp) and bool(old.get('episodeProof')))
        if action == 'apply-episodes' and not tested:
            raise ValueError('Zuerst die Folgenordner für diesen Auftrag erneut testen.')
        if episodes:
            if read(spool / 'latest-event.json').get('sonarr_download_client_type', '').lower() != 'usenet blackhole':
                raise ValueError('Folgenordner sind nur für Usenet Blackhole zulässig.')
            report.update(episodeRecovery=True, manualOnly=True, autoEligible=False)
        if not explicit and tested:
            # A general refresh must neither revoke a manual preview nor submit it.
            return None
        age = time.time() - stamp / 1e9
        if age < delay:
            if explicit:
                raise ValueError('Letzte Einzelmeldung noch zu frisch. Bitte Wartezeit abwarten.')
            if previous != 'waiting' or old.get('eventVersion') != str(stamp):
                api.write_json(path, report)
            return None
        automatic = action == 'scan' and report['autoEligible']
        if (action == 'scan' and not automatic and previous in ('tested', 'ready', 'blocked')
                and old.get('eventVersion') == str(stamp) and old.get('autoEligible') == report['autoEligible']):
            return None
        original_log = api.LOG_PATH
        try:
            api.LOG_PATH = base / '_logs' / (job + '.log')
            if api.LOG_PATH.is_symlink():
                raise ValueError('Auftragslog wird umgeleitet.')
            event, info = reconstruct(config, spool, api, episode_captures=episodes)
            report.update(info)
            if action == 'apply-episodes' and info['episodeProof'] != old['episodeProof']:
                raise ValueError('Folgen oder Extras haben sich geändert. Folgenordner erneut testen.')
            if automatic and still_importing(config, event, api):
                report['message'] = 'Sonarr bearbeitet den Download noch.'
                api.write_json(path, report)
                return report
            report.update(status='ready', message='Abschluss fehlt. Staffel, Historie und Sicherung geprüft.')
            if automatic or episodes or action in ('dry-run', 'apply'):
                args = Namespace(dry_run=action in ('dry-run', 'test-episodes'), no_extras_confirmed=False,
                                 saved_extras_confirmed=False, episode_proof=info.get('episodeProof'))
                api.log('Staffel-Wiederherstellung: ' + ('Automatik' if automatic else action))
                plan = api.process_pack(config, event, args, base, spool, job, recovered=True)
                if args.dry_run:
                    report.update(status='tested', message='Probelauf erfolgreich. Kein Upload.')
                    if episodes:
                        report['extras'] = len(plan['extras'])
                        report['message'] = 'Folgenordner geprüft. Hauptordner ungeprüft. Kein Upload.'
                else:
                    state = read(base / '_state' / (job + '.json'))
                    if state.get('status') != 'accepted_unverified':
                        raise ValueError('Übergabe nicht bestätigt. Kein weiterer automatischer Versuch.')
                    report.update(status='queued', message='An upPollo übergeben. Abschluss noch offen.')
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, HTTPException, AttributeError) as exc:
            report.update(status='blocked', autoEligible=False, message=safe_error(exc))
            if not api.LOG_PATH.is_symlink():
                api.log('Wiederherstellung angehalten: ' + report['message'])
        finally:
            api.LOG_PATH = original_log
        api.write_json(path, report)
        return report


def listing(config, base, api):
    from pack_verify import MISSING_ROOT
    from recovery_mode import editable
    mode, _ = settings(config)
    jobs = []
    for spool in (base / '_events').glob('*'):
        if not JOB.fullmatch(spool.name) or not (spool / REPORT).is_file():
            continue
        try:
            row = read(spool / REPORT)
            if row.get('job') != spool.name:
                continue
            state_path = base / '_state' / (spool.name + '.json')
            if row.get('status') == 'blocked' and os.path.lexists(state_path):
                # Ambiguous POSTs must stay visible but never become actionable again.
                row.update(locked=True, autoEligible=False)
            elif row.get('status') == 'queued':
                if state_path.is_file():
                    state = read(state_path)
                    if state.get('status') == 'cleaned':
                        row['message'] = 'Übergabe bestätigt und Transit bereinigt.'
                    elif state.get('status') == 'skipped_duplicate':
                        row['message'] = 'upPollo hat das Paket als Duplikat übersprungen.'
            elif not candidate(spool, base):
                continue
            elif (row.get('status') == 'blocked' and row.get('message') == MISSING_ROOT
                  and read(spool / 'latest-event.json').get('sonarr_download_client_type', '').lower()
                  == 'usenet blackhole'):
                # Also offer the check for reports written before this option existed.
                # Only reconstruct() under the job lock can verify the actual manifests.
                row['episodeRecovery'] = True
            row.pop('episodeProof', None)
            jobs.append(row)
        except (OSError, ValueError):
            continue
    return dict(mode=mode, dryRun=config.get('DRY_RUN', 'true') != 'false',
                extrasOnly=config.get('SONARR_EXTRAS_ONLY') == 'true', canSetMode=editable(config),
                jobs=sorted(jobs, key=lambda x: x.get('updatedAt', ''), reverse=True))


def execute(config, action, target, api):
    mode, _ = settings(config)
    raw = config.get('TRANSIT_BASE', '')
    base = Path(raw)
    if not base.is_absolute() or base.parent == base or base.resolve() != base:
        raise ValueError('Ungültiger Transitpfad.')
    if config.get('ARRPORTER_EXPECTED_TRANSIT') and Path(config['ARRPORTER_EXPECTED_TRANSIT']) != base:
        raise ValueError('Transitpfad wurde geändert. Hintergrundprozess neu starten.')
    if action == 'mode':
        from recovery_mode import set_mode
        set_mode(config, target)
        return {'message': 'Wiederherstellungsmodus gespeichert.'}
    if action in ('list', 'scan', 'refresh') and target:
        raise ValueError('Diese Aktion benötigt keine Auftrags-ID.')
    if action == 'list':
        return listing(config, base, api)
    disabled = mode == 'off' or config.get('SONARR_EXTRAS_ONLY', 'false') != 'false'
    if action == 'scan' and (disabled or config.get('DRY_RUN', 'true') != 'false'):
        return {'message': 'Hintergrundprüfung deaktiviert.'}
    if disabled:
        raise ValueError('Wiederherstellung ist deaktiviert oder SONARR_EXTRAS_ONLY ist aktiv.')
    if action in ('refresh', 'scan', 'dry-run', 'apply', *EPISODE_ACTIONS):
        api.validate_config(config)
    for folder in ('_state', '_events', '_logs'):
        directory = base / folder
        if not directory.is_dir() or directory.resolve() != directory:
            raise ValueError('Auftragsverzeichnis fehlt oder wird umgeleitet: ' + folder)
    if action in ('refresh', 'scan'):
        checked = blocked = 0
        for spool in sorted((base / '_events').iterdir()):
            try:
                if not candidate(spool, base):
                    continue
                result = process(config, base, spool, action, api)
                if result:
                    checked += 1
                    blocked += int(result['status'] == 'blocked')
            except (OSError, ValueError) as exc:
                blocked += 1
                api.log('Prüfung nicht möglich: ' + spool.name + ' ' + safe_error(exc))
        return {'message': f'Staffeln geprüft: {checked}. Angehalten: {blocked}.'}
    if action not in ('dry-run', 'apply', 'ignore', 'nfos', 'restore', *EPISODE_ACTIONS) or not target or not JOB.fullmatch(target):
        raise ValueError('Gültige Auftrags-ID erforderlich.')
    result = process(config, base, base / '_events' / target, action, api)
    if result['status'] == 'blocked':
        raise ValueError(result['message'])
    return result


def command(config, args, api):
    if args.json:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                result = execute(config, args.recovery, args.target, api)
        except Exception as exc:
            print(json.dumps({'error': safe_error(exc)}))
            sys.exit(1)
        print(json.dumps(result))
    else:
        result = execute(config, args.recovery, args.target, api)
        if 'jobs' not in result:
            print(result['message'])
        else:
            print(f"Modus: {result['mode']}. Aufträge: {len(result['jobs'])}")
            for row in result['jobs']:
                print(f"{row['job']}  {row['title']} S{row['season']}  {row['status']}  {row['message']}")

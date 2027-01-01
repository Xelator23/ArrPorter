"""One local worker for cleanup and optional Sonarr pack recovery per transit directory."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import threading


ROOT = Path(__file__).resolve().parents[1]
RELEASE = re.compile(r'versions/([0-9]+\.[0-9]+\.[0-9]+)-[0-9a-f]{16}')


def published():
    return RELEASE.fullmatch(ROOT.parent.name + '/' + ROOT.name) is not None


def next_worker():
    """Only a worker started in a published snapshot follows its publisher."""
    if not published():
        return None
    uid = os.geteuid()
    if not uid:
        raise ValueError('Veröffentlichte Worker nur als Dienstbenutzer ohne Root-Rechte ausführen.')
    config = ROOT.parent.parent
    target = os.readlink(config / 'live')
    match = RELEASE.fullmatch(target)
    if not match:
        raise ValueError('Ungültiger Link auf die aktive Version.')
    release = config / target
    if release == ROOT:
        return None
    for path in (config, ROOT.parent, release, release / 'scripts'):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
            raise ValueError('Unsicheres Versionsverzeichnis.')
    worker = release / 'scripts' / 'auto_cleanup.py'
    for path in (release / 'VERSION', worker):
        info = path.lstat()
        if not (stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1
                and not info.st_mode & 0o022):
            raise ValueError('Unsichere Versionsdatei.')
    if (os.readlink(release / 'arrporter.conf') != '../../arrporter.conf'
            or (release / 'VERSION').read_text(encoding='ascii').strip() != match[1]):
        raise ValueError('Version oder Konfigurationslink stimmt nicht überein.')
    return worker


def switch_worker(worker, app, base, fd):
    # Keep the daemon lock across exec, including workers originally started by "run".
    os.set_inheritable(fd, True)
    try:
        os.execve(sys.executable, [sys.executable, '-IB', str(worker), app, 'run',
                                   '--expected-transit', str(base), '--lock-fd', str(fd)], worker_env(app))
    finally:  # exec failed. Keep the old process locked until the next interval.
        os.set_inheritable(fd, False)


def worker_env(app):
    # Never retain credentials, import data or activation flags exported by
    # the starting hook. Every child reloads exactly the same instance.
    env = os.environ.copy()
    for key in list(env):
        if key == 'ARRPORTER_INSTANCE':
            continue
        if key.upper().startswith(('SONARR_', 'RADARR_', 'UPPOLLO_', 'QBIT_', 'ARRPORTER_', 'RT_')) or key in {
            'API_KEY', 'TRANSIT_BASE', 'DRY_RUN', 'BLACKHOLE_BASE', 'SPECIAL_GROUP', 'FILTERS_JSON',
            'CLIENT_UPLOAD_BASE', 'CLIENT_SPECIAL_BASE', 'AUTO_CLEANUP', 'CLEANUP_INTERVAL', 'XREL_CHECK',
            'SRRDB_CHECK', 'FILTER_CONFIG',
        }:
            del env[key]
    return env


def settings(app):
    if published() and os.geteuid() == 0:
        raise ValueError('Veröffentlichte Worker nur als Dienstbenutzer ohne Root-Rechte ausführen.')
    if not (ROOT / 'arrporter.conf').is_file():
        raise ValueError('Automatischer Cleanup benötigt die gemeinsame arrporter.conf.')
    script = r'''
set -Eeuo pipefail
source "$1/scripts/load-config.sh" "$1/upload_cleanup/$2" worker
recovery=off
if [[ "$ARRPORTER_ENABLED" == false ]]; then
    enabled=false
elif [[ "$2" == radarr ]]; then
    enabled=${RADARR_AUTO_CLEANUP:-false}
else
    enabled=${SONARR_AUTO_CLEANUP:-false}
    if [[ "${SONARR_EXTRAS_ONLY-false}" == false ]]; then
        recovery=${SONARR_PACK_RECOVERY-manual}
    fi
fi
printf '%s\0' "$enabled" "$DRY_RUN" "$TRANSIT_BASE" "${CLEANUP_INTERVAL:-600}" "${UPPOLLO_LOG_DIR:-}" "$recovery"
'''
    result = subprocess.run(['bash', '-c', script, 'bash', str(ROOT), app],
                            capture_output=True, check=False, env=worker_env(app))
    if result.returncode:
        raise ValueError('Cleanup-Konfiguration konnte nicht geladen werden.')
    fields = result.stdout.decode().split('\0')
    if len(fields) != 7 or fields[-1]:
        raise ValueError('Ungültige Ausgabe der Cleanup-Konfiguration.')
    enabled, dry_run, base, interval, logs, recovery = fields[:-1]
    if enabled not in {'true', 'false'} or dry_run not in {'true', 'false'}:
        raise ValueError('AUTO_CLEANUP und DRY_RUN müssen true oder false sein.')
    if recovery not in {'off', 'manual', 'auto'}:
        raise ValueError('SONARR_PACK_RECOVERY muss off, manual oder auto sein.')
    if not interval.isdigit() or not 10 <= int(interval) <= 86400:
        raise ValueError('CLEANUP_INTERVAL muss zwischen 10 und 86400 Sekunden liegen.')
    base = Path(base)
    if not base.is_absolute() or base == base.parent or base.resolve() != base:
        raise ValueError('Unsicherer Cleanup-Transitpfad.')
    cleanup = enabled == 'true' and dry_run == 'false'
    if dry_run == 'true':
        recovery = 'off'
    return dict(enabled=cleanup or recovery != 'off', cleanup=cleanup, recovery=recovery, base=base,
                interval=int(interval), logs=Path(logs) if logs else None)


def acquire(base):
    import fcntl
    state = base / '_state'
    if not state.is_dir() or state.resolve() != state:
        raise ValueError('Cleanup benötigt das reguläre _state-Verzeichnis im Transit.')
    fd = os.open(state / '.auto-cleanup-daemon.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def start(app, expected_base=None):
    config = settings(app)
    label = 'Sonarr-Hintergrundprozess' if app == 'sonarr' else 'Automatischer Cleanup'
    if not config['enabled']:
        return f'{label} deaktiviert oder Probelauf aktiv.'
    base = config['base']
    if expected_base is not None and Path(expected_base).resolve() != base:
        raise ValueError('Import und automatischer Cleanup verwenden verschiedene Transitpfade.')
    if config['recovery'] == 'off':
        check_logs(config)
    fd = acquire(base)
    if fd is None:
        return f'{label} läuft bereits.'
    try:
        logs = base / '_logs'
        if not logs.is_dir() or logs.resolve() != logs:
            raise ValueError('Cleanup benötigt das reguläre _logs-Verzeichnis im Transit.')
        # Only the daemon lock survives: movie, release and job locks belong to the hook.
        output_fd = os.open(logs / 'cleanup.log', os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(output_fd, 'ab') as output:
            process = subprocess.Popen(
                [sys.executable, '-B', str(Path(__file__).resolve()), app, 'run',
                 '--expected-transit', str(base), '--lock-fd', str(fd)],
                stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                start_new_session=True, close_fds=True, pass_fds=(fd,), env=worker_env(app))
        return f'{label} gestartet (PID {process.pid}). Log: {logs / "cleanup.log"}'
    finally:
        os.close(fd)


def check_logs(config):
    logs = config['logs']
    if logs is None or not logs.is_dir():
        raise ValueError('UPPOLLO_LOG_DIR fehlt oder ist hier nicht lesbar.')
    if not os.access(logs, os.R_OK | os.X_OK):
        raise ValueError('Leserechte auf UPPOLLO_LOG_DIR fehlen.')


def run_tasks(app, config, logger, stopped):
    tasks = []
    if config['cleanup']:
        try:
            check_logs(config)
        except (OSError, ValueError) as error:
            logger.error('Cleanup-Lauf fehlgeschlagen: %s', error)
        else:
            tasks.append(('Cleanup', ['bash', str(ROOT / 'upload_cleanup' / 'run-local.sh'), app, '--apply']))
    if app == 'sonarr' and config['recovery'] != 'off':
        tasks.append(('Pack-Prüfung', ['bash', str(ROOT / 'sonarr' / 'sonarr-uppollo.sh'), '--recovery', 'scan']))
    env = {**worker_env(app), 'ARRPORTER_AUTOMATIC': 'true', 'ARRPORTER_EXPECTED_TRANSIT': str(config['base'])}
    for name, command in tasks:
        if stopped.is_set():
            return
        try:
            with subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, encoding='utf-8', errors='replace', close_fds=True) as process:
                for line in process.stdout:
                    logger.info('%s', line.rstrip())
                code = process.wait()
            if code:
                logger.error('%s-Lauf fehlgeschlagen (Exit %s). Neuer Versuch im nächsten Intervall.', name, code)
        except (OSError, ValueError) as error:
            logger.error('%s-Lauf fehlgeschlagen: %s', name, error)


def run(app, expected_base=None, lock_fd=None):
    config = settings(app)
    base = config['base']
    if expected_base is not None and Path(expected_base) != base:
        raise ValueError('Cleanup-Transitpfad wurde geändert. Worker erneut starten.')
    if not config['enabled']:
        return
    fd = acquire(base) if lock_fd is None else lock_fd
    if fd is None:
        return
    os.set_inheritable(fd, False)
    log_path = base / '_logs' / 'cleanup.log'
    if log_path.is_symlink() or log_path.parent.resolve() != log_path.parent:
        os.close(fd)
        raise ValueError('Cleanup-Logpfad wird umgeleitet.')
    logger = logging.getLogger('arrporter.cleanup')
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(log_path, maxBytes=2 * 1024 * 1024, backupCount=2, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    logger.addHandler(handler)
    stopped = threading.Event()
    def stop(signum, frame):
        stopped.set()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info('Worker für %s gestartet. Intervall %ss.', app, config['interval'])
    try:
        while not stopped.is_set():
            try:
                instance = os.environ.get('ARRPORTER_INSTANCE', '')
                if instance and instance != app:
                    profiles = (ROOT / 'arrporter.conf').resolve().parent / 'instances'
                    if not (profiles / instance / 'settings.conf').is_file():
                        logger.info('Instanz entfernt. Worker beendet.')
                        break
                worker = next_worker()
                if worker is not None:
                    logger.info('Worker wechselt zur veröffentlichten Version %s.', worker.parents[1].name)
                    switch_worker(worker, app, base, fd)
                config = settings(app)
                if not config['enabled'] or config['base'] != base:
                    logger.info('Aufgaben deaktiviert, Probelauf aktiv oder Transit geändert. Worker beendet.')
                    break
                run_tasks(app, config, logger, stopped)
            except (OSError, ValueError):
                logger.exception('Worker konnte Konfiguration oder Version nicht laden. Neuer Versuch im nächsten Intervall.')
            stopped.wait(config['interval'])
    finally:
        logger.info('Worker beendet.')
        logger.removeHandler(handler)
        handler.close()
        os.close(fd)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('app', choices=['radarr', 'sonarr'])
    parser.add_argument('mode', choices=['start', 'run', 'status'])
    parser.add_argument('--expected-transit')
    parser.add_argument('--lock-fd', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mode == 'start':
        print(start(args.app, args.expected_transit))
    elif args.mode == 'run':
        run(args.app, args.expected_transit, args.lock_fd)
    else:
        config = settings(args.app)
        fd = acquire(config['base'])
        active = fd is None
        if fd is not None:
            os.close(fd)
        status = "läuft" if active else "ist gestoppt"
        if args.app == 'sonarr':
            print(f'Worker {status}. Cleanup {"aktiviert" if config["cleanup"] else "deaktiviert"}. '
                  f'Pack-Wiederherstellung: {config["recovery"]}.')
        else:
            print(f'Cleanup {status}; Konfiguration {"aktiv" if config["enabled"] else "deaktiviert"}.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as error:
        print('ERROR: ' + str(error), file=sys.stderr)
        sys.exit(1)

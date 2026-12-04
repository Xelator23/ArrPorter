"""Start one detached local cleanup worker per application's transit directory."""
import argparse
import fcntl
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading


ROOT = Path(__file__).resolve().parents[1]


def settings(app):
    if not (ROOT / 'arrporter.conf').is_file():
        raise ValueError('Automatischer Cleanup benötigt die gemeinsame arrporter.conf.')
    script = r'''
set -Eeuo pipefail
source "$1/scripts/load-config.sh" "$1/upload_cleanup/$2" cleanup
if [[ "$2" == radarr ]]; then enabled=${RADARR_AUTO_CLEANUP:-false}
else enabled=${SONARR_AUTO_CLEANUP:-false}; fi
printf '%s\0' "$enabled" "$DRY_RUN" "$TRANSIT_BASE" "${CLEANUP_INTERVAL:-600}" "${UPPOLLO_LOG_DIR:-}"
'''
    result = subprocess.run(['bash', '-c', script, 'bash', str(ROOT), app],
                            capture_output=True, check=False)
    if result.returncode:
        raise ValueError('Cleanup-Konfiguration konnte nicht geladen werden.')
    fields = result.stdout.decode().split('\0')
    if len(fields) != 6 or fields[-1]:
        raise ValueError('Ungültige Ausgabe der Cleanup-Konfiguration.')
    enabled, dry_run, base, interval, logs = fields[:-1]
    if enabled not in {'true', 'false'} or dry_run not in {'true', 'false'}:
        raise ValueError('AUTO_CLEANUP und DRY_RUN müssen true oder false sein.')
    if not interval.isdigit() or not 10 <= int(interval) <= 86400:
        raise ValueError('CLEANUP_INTERVAL muss zwischen 10 und 86400 Sekunden liegen.')
    base = Path(base)
    if not base.is_absolute() or base == base.parent or base.resolve() != base:
        raise ValueError('Unsicherer Cleanup-Transitpfad.')
    return dict(enabled=enabled == 'true' and dry_run == 'false', base=base,
                interval=int(interval), logs=Path(logs) if logs else None)


def acquire(base):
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
    if not config['enabled']:
        return 'Automatischer Cleanup deaktiviert oder Probelauf aktiv.'
    base = config['base']
    if expected_base is not None and Path(expected_base).resolve() != base:
        raise ValueError('Import und automatischer Cleanup verwenden verschiedene Transitpfade.')
    if config['logs'] is None or not config['logs'].is_dir():
        raise ValueError('UPPOLLO_LOG_DIR fehlt oder ist hier nicht lesbar.')
    if not os.access(config['logs'], os.R_OK | os.X_OK):
        raise ValueError('Leserechte auf UPPOLLO_LOG_DIR fehlen.')
    fd = acquire(base)
    if fd is None:
        return 'Automatischer Cleanup läuft bereits.'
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
                start_new_session=True, close_fds=True, pass_fds=(fd,))
        return f'Automatischer Cleanup gestartet (PID {process.pid}); Log: {logs / "cleanup.log"}'
    finally:
        os.close(fd)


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
    logger.info('Cleanup gestartet für %s; Intervall %ss.', app, config['interval'])
    try:
        while not stopped.is_set():
            try:
                config = settings(app)
                if not config['enabled'] or config['base'] != base:
                    logger.info('Cleanup deaktiviert, Probelauf aktiv oder Transit geändert; Worker beendet.')
                    break
                with subprocess.Popen(
                    ['bash', str(ROOT / 'upload_cleanup' / 'run-local.sh'), app, '--apply'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding='utf-8', errors='replace', close_fds=True,
                    env={**os.environ, 'ARRPORTER_AUTOMATIC': 'true', 'ARRPORTER_EXPECTED_TRANSIT': str(base)},
                ) as process:
                    for line in process.stdout:
                        logger.info('%s', line.rstrip())
                    code = process.wait()
                if code:
                    logger.error('Cleanup-Lauf fehlgeschlagen (Exit %s); neuer Versuch im nächsten Intervall.', code)
            except (OSError, ValueError):
                logger.exception('Cleanup-Lauf konnte nicht ausgeführt werden; neuer Versuch im nächsten Intervall.')
            stopped.wait(config['interval'])
    finally:
        logger.info('Cleanup beendet.')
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
        print(f'Cleanup {"läuft" if active else "ist gestoppt"}; '
              f'Konfiguration {"aktiv" if config["enabled"] else "deaktiviert"}.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as error:
        print('ERROR: ' + str(error), file=sys.stderr)
        sys.exit(1)

"""Read a limited public view of one local ArrPorter job log on Linux."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat

from ui_activity import BLACKHOLE_ERRORS, JOB, STAMP, client_text
from ui_srrdb import srrdb_reason


HEAD = 4 * 1024
TAIL = 64 * 1024
MAX_LINES = 200
KEEP_START = 5
MAX_LINE = 2048
HIDDEN = '[Details ausgeblendet]'


@contextmanager
def _directory(base):
    """Pin each path component with openat. Never resolve a supplied symlink."""
    if base.anchor != '/' or base.parent == base or '..' in base.parts:
        raise OSError
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open('/', flags)
    try:
        for part in (*base.parts[1:], '_logs'):
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _regular(meta):
    return stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_mode & 0o444


def _window(fd, size):
    """Keep initial context on a long run. Only include complete lines at the cut."""
    large = size > HEAD + TAIL
    if large:
        start = os.read(fd, HEAD).split(b'\n', KEEP_START)[:-1]
        os.lseek(fd, size - TAIL - 1, os.SEEK_SET)
        text = os.read(fd, TAIL + 1).partition(b'\n')[2]
    else:
        start = []
        text = os.read(fd, size)
    rows = text.split(b'\n')
    if not rows[-1]:
        rows.pop()
    truncated = large or len(rows) > MAX_LINES
    if truncated:
        if not large:
            start = rows[:KEEP_START]
        rows = start + rows[-(MAX_LINES - len(start)):]
    return rows, truncated


def _read(base, name):
    with _directory(base) as directory:
        before = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if not _regular(before):
            raise OSError
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
        fd = os.open(name, flags, dir_fd=directory)
        try:
            opened = os.fstat(fd)
            if not _regular(opened) or not os.path.samestat(opened, before):
                raise OSError
            result = _window(fd, opened.st_size)
            # Do not publish bytes if a directory or the log was replaced during the read.
            with _directory(base) as check:
                current = os.stat(name, dir_fd=check, follow_symlinks=False)
                if (not _regular(current) or not os.path.samestat(current, opened)
                        or not os.path.samestat(os.fstat(check), os.fstat(directory))):
                    raise OSError
            return result
        finally:
            os.close(fd)


# A private log can contain arbitrary curl output, tracebacks, paths or server replies.
# Emit only recognized hook messages. Free text must never pass through by default.
_STAMP = re.compile('^' + STAMP + ' ')
IGNORED_NFOS = re.compile(
    r'Ignoriert\. NFOs: (?:'
    r'[0-9]{1,6} verlinkt, [0-9]{1,6} bereits vorhanden\.'
    r'|[0-9]{1,6} geplant, [0-9]{1,6} bereits vorhanden\. Probelauf\.'
    r'|Keine passenden Sicherungen gefunden\.'
    r'|Verknüpfung fehlgeschlagen\. Auftragsprotokoll prüfen\.)'
)
_PUBLIC = re.compile(
    r'Quelle: (?:blackhole|torrent|usenet); Client-Typ: (?:usenet ?blackhole|qbittorrent|sabnzbd|nzbget)'
    r'|SKIP: Staffel manuell ignoriert\. Keine Übergabe an upPollo\.'
    r'|SKIP: Wiederaufgenommene Staffel wartet auf manuelle Freigabe\.'
    r'|NFO-Prüfung angehalten: (?:Mehrere NFOs mit demselben Zielnamen\.|Extras-Sicherung wurde verändert'
    r'|Extras-Sicherung fehlt oder wird umgeleitet|Falsche Extras-Zuordnung|Doppelte Episodenquelle\.'
    r'|Folge [0-9]+: keine Meldung zur aktuellen Sonarr-Datei-ID\.'
    r'|Ungültige Episode oder überlappende Ordner\.|Importierte Folge fehlt oder liegt außerhalb der Serie'
    r'|Mehrere Zielordner für denselben Download\. Keine Extras verlinkt\.)'
    r'|(?:Sonarr-Hintergrundprozess|Automatischer Cleanup) (?:läuft bereits|deaktiviert oder Probelauf aktiv)\.'
    r'|Extras: \d+ aktuelle Dateien übernommen\.'
    r'|Blackhole: Release ermittelt über (?:Radarr|Downloadordner|Dateiname|Radarr-API|srrDB-CRC32|Lokaler Name)\.'
    r'|Extras: Quellpfad gesichert\. Warte auf On Import Complete\.'
    r'|Extras: Übernehme die gesicherten Extras aus den Einzelmeldungen\.'
    r'|Extras: Verifizierte Sicherung aus der Einzelmeldung verwendet; Originalordner inzwischen entfernt\.'
    r'|Blackhole: Ursprüngliche Downloadseite unbekannt; Quellenfilter entfällt\. '
    r'(?:Release- und Vollständigkeitsprüfungen bleiben aktiv|Keine qBittorrent-Quellabfrage erforderlich)\.'
    r'|Wiederherstellung: Verifizierte Sicherung des Staffelpacks verwendet\.'
    r'|Staffel-Wiederherstellung: (?:Automatik|dry-run|apply)'
    r'|Transit: Doppelte gleichnamige Release-Ordner bei \d+ Dateien entfernt\.'
    r'|Transit: Direkte Einzeldatei geplant \(keine Extras, kein srrDB-Eintrag\)\.'
    r'|xREL: Namensabgleich deaktiviert\.'
    r'|srrDB WARNUNG: Untertitel nur lokal geprüft\. Originalnamen und CRC32 sind nicht vollständig durch srrDB bestätigt\.'
    r'|srrDB: Dateien mit bestätigter CRC32: \d+\. Nur lokal geprüfte Untertiteldateien: \d+\.'
    r'|srrDB: \d+ lokale NFO-Dateien geprüft, ein Original geplant\.'
    r'|DRY RUN OK: Kein Video-Transit und kein Upload; Plan/Extras-Sicherung gespeichert\.'
    r'|HTTP 2\d\d: Übergabe beantwortet\. Verarbeitung NICHT bestätigt; Transit bleibt erhalten\.'
    r'|Kein automatischer Cleanup ohne dokumentierte Abschlussbestätigung und verifizierten endgültigen Dateipfad\.'
    r'|ERROR: Abbruch in Zeile \d+\.'
    r'|ERROR: (?:Transitordner|Zielordner) fehlt oder wird umgeleitet\.'
    r'|ERROR: (?:Importvideo fehlt oder ist ein Symlink|Transitdatei fehlt|Release-Titel fehlt)'
    r'|ERROR: (?:qBittorrent-Login fehlgeschlagen|qBittorrent hat den Login nicht bestätigt\.)'
    r'|ERROR: (?:Kein Downloadordner und keine passende Extras-Sicherung|Hardlink-Verifizierung fehlgeschlagen)'
    r'|ERROR: (?:Historie und Sammelmeldung lassen sich nicht eindeutig zuordnen|Originaldatei liegt außerhalb des Downloadordners)'
    r'|ERROR: Blackhole: (?:Einzelfolge nicht eindeutig zugeordnet|Pack enthält nicht exakt alle Episoden der Sonarr-Staffelliste)'
    r'|ERROR: PENDING: Import enthält nicht exakt alle beim Grab erwarteten Episoden'
    r'|ERROR: NFO-IMDb widerspricht Radarr oder enthält mehrere IDs\.'
    r'|ERROR: srrDB: Unbekannter Block in der Subs-SRR \(0x[0-9a-f]{2}\)\.'
    r'|ERROR: upPollo HTTP \d{3}; Transit bleibt erhalten'
    r'|ERROR: HTTP \d{3} von upPollo\. Kein automatischer Wiederholungsversuch\. Transit bleibt erhalten\.'
    r'|ERROR: Netzwerkfehler/Timeout: Annahme unklar\. Transit bleibt erhalten; vor Wiederholung upPollo prüfen\.'
    r'|ERROR: upPollo-Antwort unklar; kein automatischer Wiederholungsversuch'
    r'|ERROR: upPollo hat queued nicht bestätigt; Transit bleibt erhalten'
    r'|ERROR: (?:FileNotFoundError|PermissionError|OSError|ValueError|TimeoutError): Verarbeitung abgebrochen'
    r'|(?:SKIP|ERROR: FILTER): Keine erlaubte Auflösung (?:erkannt\.|für eine Datei erkannt)'
)
# Keep known static prefixes before a private field. Never return the remainder.
_PREFIX = re.compile(
    r'START: Modus=(?:true|false) \(true=Test\), Job='
    r'|PLAN OK: (?:SingleEpisode|SeasonPack); \d+ Videos; \d+ Extras; Job='
    r'|QUEUED: Ein Auftrag an upPollo übergeben\. Transit bleibt bis zum geprüften Cleanup erhalten\. Job='
    r'|GRAB gespeichert: |Einzelmeldung gespeichert; warte auf On Import Complete: '
    r'|(?:EXTRAS OK|DRY RUN OK): \d+ Hardlinks? (?:geplant|angelegt), \d+ bereits identisch\. Ziel: '
    r'|DRY RUN OK: Kein Transit angelegt, kein Upload\. Geplanter Pfad: '
    r'|Transit: (?:file|directory); Pfad=|Transit: Einzelne MKV ohne Extras wird direkt übergeben: '
    r'|(?:Automatischer Cleanup|Sonarr-Hintergrundprozess) gestartet \(PID \d+\)\. Log: '
    r'|Extras: (?:Sicherung bestätigt für |Alte NFO entfernt: |Pack-Hauptordner vollständig gesichert: )'
    r'|Usenet-Indexer geprüft: |Prüfung OK: Release=|Status: |Vorhandener Status: '
    r'|SKIP: (?:Vorgang bereits angelegt\. Vor erneutem Upload Status prüfen: |Auftrag besitzt bereits einen Status; kein erneuter POST: )'
    r'|SKIP: (?:Gesperrter (?:Tracker|Usenet-Indexer|Name)|Keine (?:eindeutige, )?brauchbare NFO)'
    r'|ERROR: FILTER: (?:Gesperrte Quelle|Brauchbare NFO|Gruppe)'
    r'|WARNING: (?:Automatischer Cleanup konnte nicht gestartet werden|Frühe Pack-Sicherung nicht möglich)'
    r'|(?:ERROR: )?xREL: (?:Kein Eintrag|Release-Eintrag|Release-Name weicht ab|Abruf fehlgeschlagen)'
    r'|(?:ERROR: )?srrDB: (?:Kein Eintrag|Original-NFO geladen und geprüft|Download-NFO durch geprüftes Original ersetzt'
    r'|Lokale NFO bestätigt, kein Download erforderlich'
    r'|Schreibweise (?:für den Transitordner|der Referenz) bestätigt: '
    r'|Sample übersprungen|CRC32 weicht ab|CRC32-Referenz fehlt|fehlt:|unerwarteter Name/Pfad|Abruf von'
    r'|Zeitüberschreitung|Metadaten nicht abrufbar|Untertitel unter|Lokale Untertitelprüfung fehlgeschlagen: '
    r'|Unbekannter Block in der Subs-SRR)'
    r'|ERROR: (?:Upload-Zielbasis fehlt oder ist nicht eingebunden|Upload-Ziel existiert bereits'
    r'|Originalordner nicht mehr verfügbar|Nicht unterstützter Download-Client|Hardlink nicht möglich'
    r'|Namenskonflikt im Serienordner|Transitpfad existiert bereits|Konfiguration fehlt)'
)
_LABEL = re.compile(r'(?:ERROR: FILTER: |SKIP: )Gesperrter? (?:tag|Tag|Gruppe|resolution|Auflösung): '
                    r'|Client-Name: ')
_KIND = re.compile(r'(?:ERROR|WARNING|SKIP|CHECK OK|PLAN OK|QUEUED|DRY RUN OK|Transit|Extras|EXTRAS OK|'
                   r'xREL|srrDB|srrDB OK|START|Wiederherstellung angehalten|PENDING|FILTER): ')


def _public(body, job):
    if body.startswith('ERROR: Blackhole: ') and body.removeprefix('ERROR: Blackhole: ') in BLACKHOLE_ERRORS:
        return body
    if _PUBLIC.fullmatch(body) or IGNORED_NFOS.fullmatch(body):
        return body
    if body.startswith('NFO-Prüfung angehalten: '):
        reason = body.removeprefix('NFO-Prüfung angehalten: ')
        if reason.startswith('Namenskonflikt im Serienordner:'):
            return 'NFO-Prüfung angehalten: Gleichnamige Datei mit anderem Inhalt im Serienordner.'
        if reason.startswith('Hardlink nicht möglich'):
            return 'NFO-Prüfung angehalten: Hardlink nicht möglich. Dateisystem und Rechte prüfen.'
        return 'NFO-Prüfung angehalten. Sonarr-Zuordnung und lokales Auftragslog prüfen.'
    match = _LABEL.match(body)
    if match and client_text(body[match.end():]):
        return body
    # Retain useful HTTP status numbers, never arbitrary errors or response bodies.
    if body == 'xREL: HTTP 403 bei api.xrel.to. Wechsel zu api-alternate.xrel.top.':
        return 'xREL: HTTP 403. Wechsel zum alternativen Server.'
    if (body.startswith('ERROR: srrDB: Untertitel unter ') and
            body.endswith(' angekündigt, lokal fehlen passende Untertitel.')):
        return 'ERROR: srrDB: Untertitel unter ' + HIDDEN + ' angekündigt, lokal fehlen passende Untertitel.'
    if reason := srrdb_reason(body):
        return 'ERROR: srrDB: ' + reason[1].replace('\n', ' · ')
    code = re.search(r'\bHTTP(?: Error)?[ :]+([1-5][0-9]{2})\b', body)
    if code:
        prefix = re.match(r'(?:ERROR: )?(?:xREL: |srrDB: |upPollo )?', body)[0]
        return prefix + 'HTTP ' + code[1] + ' ' + HIDDEN
    checked = re.fullmatch(r'srrDB OK: .+, (\d+ Dateinamen, Pfade und CRC32-Prüfsummen stimmen überein\.)', body)
    if checked:
        return 'srrDB OK: [Release], ' + checked[1]
    match = _PREFIX.match(body)
    if match:
        suffix = body[match.end():]
        if suffix == job or suffix.startswith(job + '; Path='):
            return match[0] + job + ('' if suffix == job else '; Path=[Pfad]')
        return match[0] + ('' if match[0].endswith((' ', '=')) else ' ') + HIDDEN
    kind = _KIND.match(body)
    return (kind[0] if kind else '') + HIDDEN


def _format(rows, truncated, job):
    lines = []
    redacted = False
    for raw in rows:
        try:
            line = raw.removesuffix(b'\r').decode('utf-8') if len(raw) <= MAX_LINE else ''
        except UnicodeDecodeError:
            line = ''
        stamp = _STAMP.match(line)
        prefix = stamp[0] if stamp else ''
        safe = prefix + _public(line[len(prefix):], job)
        lines.append(safe)
        redacted |= safe != line
    return dict(lines=lines, truncated=truncated, redacted=redacted)


def read_log(bases: dict[str, Path], service: str, job: str) -> dict:
    """Return a bounded sanitized job transcript, with one indistinguishable failure."""
    try:
        if (service not in ('radarr', 'sonarr') or not isinstance(job, str) or not JOB.fullmatch(job)
                or not hasattr(os, 'O_PATH')):
            raise OSError
        rows, truncated = _read(Path(bases[service]), job + '.log')
    except (OSError, KeyError, TypeError, ValueError):
        raise FileNotFoundError('Auftragsprotokoll nicht verfügbar.') from None
    return _format(rows, truncated, job)

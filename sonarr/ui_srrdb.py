"""Public srrDB diagnostics shared by the activity list, job details and log."""
import json
import re


_PREFIX = 'ERROR: srrDB: '
_STOP = '. Keine Übergabe an upPollo.'
# Only recognized release labels and media filenames may be printed. Never
# shorten arbitrary paths to their basename or echo a remote error string.
_PRIVATE = re.compile(
    r'\.\.|\d+\.\d+\.\d+\.\d+|[a-z0-9]{28,}|(?:api|access|private)[._ -]*key|passw|token|secret|'
    r'bearer|authorization|cookie|credential|session|\b(?:sid|pwd|pass|private|login)\b|'
    r'\.(?:invalid|example|internal|local|com|net|org|io)\b', re.I)
_MEDIA = re.compile(r'(?:(?:subs|subtitles|vobsubs)/)?([^/]+\.(?:mkv|mp4|nfo|srr|idx|sub|srt|vtt|ass|ssa|sup|ifo))', re.I)
_SRR_ERRORS = {
    'Ungültige Subs-SRR.', 'Abgeschnittener SRR-Block.', 'Ungültige SRR-Blocklänge.',
    'Ungültiger SRR-Dateiblock.', 'Ungültiger gespeicherter Dateiname.', 'Unvollständige SRR-Datei.',
    'Ungültiger SRR-Volumenkopf.', 'Unlesbarer oder nicht unterstützter RAR-Dateiname.',
    'Unvollständiger RAR-Dateiname.', 'Unvollständige RAR-Metadaten in der Subs-SRR.',
    'Subs-SRR ohne lesbare Untertitelliste.',
}
_REFERENCE_ERRORS = {
    'Dateiname fehlt.', 'Ungültiger Referenzpfad.', 'Ungültige API-Antwort.',
    'Unerwartete Antwort auf die Release-Abfrage.', 'Ungültiger Dateieintrag.',
    'Dateiliste files fehlt.', 'Dateiliste archived-files fehlt.',
    'Keine prüfbare Videodatei im Release-Eintrag.', 'Metadaten überschreiten das Größenlimit.',
    'Doppelte Dateipfade im Transitplan.', 'Direkte Übergabe erfordert genau eine Datei.',
    'Ungültige Antwort auf die Release-Suche.', 'Unvollständige Trefferliste bei der Release-Suche.',
    'Release-Name im Suchergebnis fehlt.', 'Unsicherer Release-Name im Suchergebnis.',
    'Zu viele mögliche Releases für eine eindeutige MKV-Zuordnung.',
    'Unvollständige Dateiliste bei der Release-Suche.', 'Keine reguläre MKV für die Release-Suche.',
    'MKV-Größe oder CRC32 bei der Release-Suche nicht prüfbar.',
    'Keine eindeutige Haupt-MKV bei der Release-Suche.', 'Release-Details eines Suchtreffers fehlen.',
    'Keine MKV mit passender Größe in den Suchtreffern.', 'MKV während der Release-Suche verändert.',
    'CRC32 der MKV stimmt mit keinem Suchtreffer überein.', 'Mehrere Releases mit gleicher MKV-Größe und CRC32.',
    'Release-Suche oder Lesen der MKV fehlgeschlagen.',
    'Bestätigter Suchtreffer bei der Abschlussprüfung nicht mehr verfügbar.',
}
_NFO_ERRORS = {
    'NFO-Dateien in unterschiedlichen Ordnern.', 'Unsichere lokale NFO-Datei.',
    'Lokale NFO überschreitet das Größenlimit.', 'Original-NFO ist nicht brauchbar.',
    'Keine eindeutige, brauchbare Original-NFO.', 'NFO seit der Sicherung verändert.',
    'Download-NFOs nur teilweise vorhanden.', 'NFOs stammen nicht aus demselben Quellordner.',
    'Mehrdeutige NFO-Quelle ohne bestätigten Release-Ordner.',
    'Mehrdeutige NFO-Zuordnung in unterschiedlichen Ordnern.', 'Unvollständiger NFO-Ersatzplan.',
    'NFO während der Prüfung ausgetauscht.', 'NFO vor der Sicherung ausgetauscht.',
    'NFO vor der Übernahme verändert.', 'NFO vor der Bereinigung verändert.',
    'NFO-Hardlink nicht verifiziert.', 'NFO-Sicherung fehlt.', 'Umgeleiteter NFO-Pfad.',
    'Keine reguläre NFO-Datei.', 'Unsicherer NFO-Basisordner.',
    'Unterschiedliche NFO-Inhalte mit derselben Referenz-CRC32.',
    'Unsicherer NFO-Pfad.', 'Ungültige NFO-Sicherung.', 'Umgeleiteter NFO-Ordner.',
    'Geprüfte Original-NFO fehlt.', 'Original-NFO nicht übernommen.',
}
_SUB_ERRORS = (
    'ungültige Textzeile in', 'keine Untertitel in', 'SUB-Datei leer oder unvollständig für',
    'ungültiger IDX-Eintrag in', 'ungültige SUB-Position in', 'IDX-Verweis ohne passendes SUB-Paket in',
    'keine IDX-Verweise in', 'ungültiger SUP-Abschnitt in', 'unvollständige SUP-Datei',
    'keine abgeschlossene PGS-Spur in', 'ungültiger WebVTT-Kopf in', 'ungültige Zeitangabe in',
    'leerer Untertiteleintrag in', 'keine vollständige Textspur in', 'mehrdeutige Zuordnung für',
    'ungültiger Pfad für', 'ungültige IFO oder zugehörige Spur fehlt für',
)


def _label(value):
    return (re.fullmatch(r'[\w(][\w .()+\[\]-]{0,199}', value) and value.isprintable()
            and not _PRIVATE.search(value))


def _file(value):
    match = _MEDIA.fullmatch(value)
    return '„' + value + '“' if match and _label(match[1]) else 'eine Datei'


def _comparison(text):
    subject = 'Release-Ordner' if text.startswith('Release-Ordner') else 'Release-Name'
    detail = f'Der {subject} weicht von srrDB ab.'
    pair = re.fullmatch(r"Release-(?:Ordner|Name) erwartet '([^']+)', geplant '([^']+)'\.?", text)
    if pair and _label(pair[1]) and _label(pair[2]):
        if pair[1].casefold() == pair[2].casefold():
            detail = f'Die Groß- und Kleinschreibung im {subject} weicht von srrDB ab.'
        detail += f'\nsrrDB  „{pair[1]}“\nGeplant  „{pair[2]}“'
    return subject + ' weicht ab', detail


def _problem(part):
    if part.startswith(('Release-Ordner erwartet ', 'Release-Name erwartet ')):
        return _comparison(part)
    if part.startswith('fehlt: '):
        return 'Datei fehlt', 'Lokal fehlt ' + _file(part.removeprefix('fehlt: ')) + '.'
    if part.startswith('unerwarteter Name/Pfad: '):
        path = re.sub(r' \(lokal CRC32 [A-F0-9]{8}\)$', '', part.partition(': ')[2])
        return 'Unerwartete Datei', 'Im Transitplan steht ' + _file(path) + ' unter einem unerwarteten Namen oder Pfad.'
    if part.startswith('CRC32-Referenz fehlt: '):
        return 'CRC32 fehlt', 'srrDB liefert keine CRC32 für ' + _file(part.partition(': ')[2]) + '.'
    if part.startswith(('CRC32 weicht ab: ', 'CRC32 der geladenen NFO weicht ab: ')):
        nfo = part.startswith('CRC32 der geladenen NFO')
        name, _, checksums = part.partition(': ')[2].rpartition(' (')
        match = re.fullmatch(r'srrDB ([0-9A-F]{8}), (lokal|Download) ([0-9A-F]{8})\)', checksums)
        detail = 'Die heruntergeladene NFO hat eine falsche CRC32.' if nfo else 'Die CRC32 weicht von srrDB ab.'
        if match:
            detail += f'\n{_file(name)} · srrDB {match[1]} · {match[2]} {match[3]}'
        return 'CRC32 weicht ab', detail


def _download(text):
    nfo = text.startswith('Original-NFO ')
    if nfo:
        action = 'ArrPorter konnte die Original-NFO nicht laden.'
    elif '.srr ' in text.lower():
        action = 'ArrPorter konnte die Untertitel-Metadaten nicht laden.'
    else:
        action = 'ArrPorter konnte die Release-Daten nicht laden.'
    code = re.search(r'\bHTTP(?: Error)?[ :]+([1-5][0-9]{2})\b', text)
    if code:
        if code[1] == '302':
            return 'HTTP 302', action + ' ArrPorter hat die Weiterleitung von srrDB (HTTP 302) abgelehnt.'
        return 'HTTP ' + code[1], f'{action} srrDB meldet HTTP {code[1]}.'
    if re.search(r'timed out|timeout|zeitüberschreitung', text, re.I):
        return 'Zeitüberschreitung', action + ' Die Verbindung zu srrDB hat zu lange gedauert.'
    if re.search(r'CERTIFICATE_VERIFY_FAILED|certificate verify failed', text, re.I):
        return 'Zertifikatsfehler', action + ' Die Prüfung des TLS-Zertifikats ist fehlgeschlagen.'
    if re.search(r'name or service not known|name resolution|nodename nor servname', text, re.I):
        return 'DNS-Fehler', action + ' Der Servername konnte nicht aufgelöst werden.'
    return 'NFO nicht abrufbar' if nfo else 'Abruf fehlgeschlagen', action


def _nfo_conflict(text):
    # Older hooks end the line after the directory. The release root "." plus
    # the final punctuation appears as ".." and is not a parent directory.
    location, _, data = text.partition(' Kandidaten: ')
    where = 'im Hauptordner des Releases' if location.endswith(' unter ..') else 'im selben Unterordner'
    detail = f'Mehrere NFO-Dateien kommen {where} infrage.'
    try:
        pair = json.loads(data) if data else None
    except (ValueError, RecursionError):
        pair = None
    if isinstance(pair, dict) and isinstance(pair.get('identical'), bool):
        names = pair.get('names')
        if (isinstance(names, list) and len(names) == 2 and
                all(isinstance(n, str) and n.lower().endswith('.nfo') and _label(n) for n in names)):
            comparison = 'haben denselben Inhalt' if pair['identical'] else 'haben unterschiedlichen Inhalt'
            detail += f'\n„{names[0]}“ und „{names[1]}“ {comparison}.'
            if pair['identical']:
                detail += ' Eine eindeutige srrDB-Vorgabe fehlt.'
            return 'NFO nicht eindeutig', detail
    return 'NFO nicht eindeutig', detail + ' Prüfe, welche NFO zum Release gehört.'


def _diagnose(text):
    if text in _NFO_ERRORS:
        return 'NFO-Prüfung', text
    if text.startswith('NFO-Wiederherstellung unvollständig.'):
        return 'NFO-Wiederherstellung', 'Die ursprünglichen NFOs konnten nicht vollständig wiederhergestellt werden. Prüfe die Sicherung im lokalen Protokoll.'
    if text.startswith(('Abruf von ', 'Abruf fehlgeschlagen', 'Metadaten nicht abrufbar', 'Original-NFO ', 'Zeitüberschreitung')):
        return _download(text)
    if text in _SRR_ERRORS or re.fullmatch(r'Unbekannter Block in der Subs-SRR \(0x[0-9a-f]{1,2}\)\.', text):
        return 'Untertitelarchiv', 'Die Untertitel-Metadaten sind nicht lesbar. ' + text
    reference = text.removesuffix('.') + '.'
    if reference in _REFERENCE_ERRORS:
        return 'Release-Prüfung', reference
    if text.startswith('Untertitel unter '):
        if text.endswith(' angekündigt, lokal fehlen passende Untertitel.'):
            return 'Untertitel fehlen', 'Im erwarteten Ordner fehlen die von srrDB angekündigten Untertitel.'
        return 'Untertitel nicht prüfbar', 'srrDB kündigt Untertitel an. Die Originalnamen lassen sich nicht bestätigen.'
    if text.startswith('Mehrdeutige NFO-Zuordnung unter '):
        return _nfo_conflict(text)
    if text.startswith('Unvollständige Archivfolge in '):
        return 'Untertitelarchiv unvollständig', 'In den srrDB-Daten fehlen Teile des Untertitelarchivs.'
    for marker, issue in (
        ('Mehrdeutige CRC32-Zuordnung für ', 'CRC32 nicht eindeutig'),
        ('Widersprüchliche CRC32 für ', 'Widersprüchliche CRC32'),
        ('Ungültige CRC32 für ', 'Ungültige CRC32'),
        ('CRC32 der Metadaten fehlt oder stimmt nicht für ', 'CRC32 der Untertitel-Metadaten'),
        ('Unsicherer oder kollidierender Referenzpfad: ', 'Pfadkonflikt'),
        ('Ungültiger MKV-Namensvorschlag: ', 'Ungültiger MKV-Name'),
        ('Mehrdeutige MKV-Schreibweise: ', 'MKV-Name nicht eindeutig'),
    ):
        if text.startswith(marker):
            value = re.sub(r' \([0-9A-F]{8}\)$', '', text[len(marker):].removesuffix('.'))
            return issue, marker + _file(value) + '.'
    # The checker can report several differences in one line. Limit the dashboard
    # payload even for a season pack with hundreds of mismatches.
    parts = text.split('; ')
    first = _problem(parts[0])
    if first:
        lines = [first[1]]
        for part in parts[1:6]:
            if problem := _problem(part):
                lines.append(problem[1])
        if len(parts) > 6:
            lines.append(f'{len(parts) - 6} weitere Abweichungen im lokalen Protokoll.')
        return first[0], '\n'.join(lines)


def srrdb_reason(line):
    """Return a short label and a safe explanation, or None for unrecognized text."""
    if not line.startswith(_PREFIX):
        return None
    text = line[len(_PREFIX):].removesuffix(_STOP)
    if text.startswith('Lokale Untertitelprüfung fehlgeschlagen: '):
        reason = text.partition(': ')[2].removesuffix('.')
        if reason.startswith('fehlender Partner '):
            missing = _file(reason.removeprefix('fehlender Partner '))
            return 'Untertiteldatei fehlt', f'Zum IDX/SUB-Paar fehlt {missing}.'
        for marker in _SUB_ERRORS:
            if reason.startswith(marker + ' '):
                detail = marker[0].upper() + marker[1:] + ' ' + _file(reason[len(marker) + 1:]) + '.'
                return 'Untertitel lokal nicht prüfbar', detail
        return None
    if result := _diagnose(text):
        return 'srrDB · ' + result[0], result[1]

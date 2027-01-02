"""Reconstruct a missing Sonarr season import under the caller's job lock, read-only."""
import hashlib
import json
import os
from http.client import HTTPException
from pathlib import Path
import re
from urllib.parse import urlencode


F = 'sonarr_episodefile_'
FIELDS = (('ids', 'id'), ('paths', 'path'), ('relativepaths', 'relativepath'),
          ('qualities', 'quality'), ('qualityversions', 'qualityversion'),
          ('releasegroups', 'releasegroup'), ('scenenames', 'scenename'))
COMMON = ('sonarr_series_id', 'sonarr_series_path', 'sonarr_series_tvdbid',
          'sonarr_series_tmdbid', 'sonarr_series_imdbid', 'sonarr_series_title',
          'sonarr_download_id', 'sonarr_download_client_type', 'sonarr_download_client')


class _Rejected(ValueError):
    """Only these messages are safe to show in the job list."""


def _require(ok, message):
    if not ok:
        raise _Rejected(message)


def _read(path):
    _require(path.is_file() and not path.is_symlink(), 'Meldung fehlt oder ist umgeleitet.')
    event = json.loads(path.read_text(encoding='utf-8'))
    _require(isinstance(event, dict) and all(isinstance(v, str) for v in event.values()),
             'Ungültige Sonarr-Meldung.')
    return event


def _positive(value):
    return bool(re.fullmatch(r'[1-9][0-9]*', str(value)))


def _absolute(value):
    path = Path(value)
    _require(path.is_absolute() and path != path.parent and '..' not in path.parts
             and path.resolve() == path, 'Unsicherer oder umgeleiteter Pfad.')
    return path


def _pack_root(config, first, grab, season, blackhole):
    source = _absolute(first[F + 'sourcepath'])
    if blackhole:
        base = _absolute(config.get('BLACKHOLE_BASE') or '/data/downloads/complete/tv')
        _require(base in source.parents and source.parent != base,
                 'Blackhole benötigt einen eigenen Packordner direkt unter BLACKHOLE_BASE.')
        root = base / source.relative_to(base).parts[0]
        # A series name or a shared parent alone cannot prove a season release.
        markers = re.findall(r'(?<![a-z0-9])s([0-9]+)', root.name, re.I)
        _require(len(markers) == 1 and int(markers[0]) == season
                 and re.search(r'(?<![a-z0-9])s[0-9]{1,3}(?![a-z0-9]|[-+][0-9]{1,3}(?![0-9]))', root.name, re.I)
                 and not re.search(r'(?<![a-z0-9])(?:e|ep|episode)[. _-]*[0-9]', root.name, re.I),
                 'Blackhole-Ordner bezeichnet keine eindeutige Staffel.')
    else:
        _require(grab is not None, 'Für diesen Client fehlt der SeasonPack-Grab.')
        candidates = [p for p in source.parents if p.name == grab.get('sonarr_release_title')]
        _require(len(candidates) == 1, 'Kein eindeutiger Packordner mit dem Grab-Namen.')
        root = candidates[0]
    if grab is not None:
        _require(grab.get('sonarr_eventtype') == 'Grab' and grab.get('sonarr_release_releasetype') == 'SeasonPack'
                 and grab.get('sonarr_release_title') == root.name
                 and grab.get('sonarr_series_id') == first['sonarr_series_id']
                 and grab.get('sonarr_download_id') == first['sonarr_download_id']
                 and grab.get('sonarr_release_seasonnumber', str(season)) == str(season)
                 and all(not grab.get(key) or grab[key] == first.get(key)
                         for key in ('sonarr_download_client_type', 'sonarr_download_client', 'sonarr_series_tvdbid')),
                 'Grab widerspricht dem Staffelpack.')
    return root


def _groups(events, root, series, *, local_only=False):
    groups, file_owners = {}, {}
    for row in events:
        _require(row.get('sonarr_eventtype') == 'Download' and not row.get(F + 'paths')
                 and all(row.get(key) == events[0].get(key) for key in (*COMMON, F + 'seasonnumber'))
                 and (local_only or (row.get('sonarr_release_releasetype', '') in ('', 'SeasonPack')
                                     and row.get('sonarr_release_title', '') in ('', root.name))),
                 'Einzelmeldungen für unterschiedliche Aufträge, Serien oder Staffeln.')
        number, episode, file_id = (row[F + field] for field in ('episodenumbers', 'episodeids', 'id'))
        _require(all(_positive(v) for v in (number, episode, file_id))
                 and file_owners.setdefault(file_id, episode) == episode,
                 'Mehrfachfolge oder uneindeutige Datei-ID.')
        src, dst = _absolute(row[F + 'sourcepath']), _absolute(row[F + 'path'])
        _require((root is None or root in src.parents) and series in dst.parents
                 and (not row.get(F + 'sourcefolder') or Path(row[F + 'sourcefolder']) == src.parent)
                 and (not row.get(F + 'relativepath') or str(dst.relative_to(series)) == row[F + 'relativepath'])
                 and (local_only or row.get(F + 'quality')) and all('|' not in row.get(F + key, '') for _, key in FIELDS),
                 'Einzelmeldung mit widersprüchlichem Pfad oder fehlender Qualität.')
        groups.setdefault(episode, []).append(row)
    _require(len(groups) >= 2, 'Mindestens zwei verschiedene Folgen erforderlich.')
    return groups


def _select(groups, episodes, season, series_id):
    _require(isinstance(episodes, list) and all(type(e['seasonNumber']) is int for e in episodes),
             'Ungültige Episodenliste von Sonarr.')
    regular = [e for e in episodes if e['seasonNumber'] == season]
    _require(len(regular) == len(groups) and {str(e['id']) for e in regular} == set(groups)
             and all(_positive(e['episodeNumber']) for e in regular)
             and len({e['episodeNumber'] for e in regular}) == len(regular),
             f'S{season:02}: {len(groups)} gemeldete und {len(regular)} reguläre Folgen. '
             'Episoden-IDs nicht vollständig oder uneindeutig.')
    selected = []
    for episode in sorted(regular, key=lambda e: e['episodeNumber']):
        number = episode['episodeNumber']
        rows = groups[str(episode['id'])]
        _require(str(episode.get('seriesId', series_id)) == series_id
                 and all(r[F + 'episodenumbers'] == str(number) for r in rows)
                 and len({(r[F + 'sourcepath'], r[F + 'path']) for r in rows}) == 1,
                 f'Folge {number}: widersprüchliche Serien-, Folgen- oder Pfadzuordnung.')
        # Older file IDs are harmless only when they refer to exactly the same import.
        current = [r for r in rows if r[F + 'id'] == str(episode.get('episodeFileId'))]
        _require(episode.get('hasFile') is True and current,
                 f'Folge {number}: keine Meldung zur aktuellen Sonarr-Datei-ID.')
        _require(len({tuple(r.get(F + key, '') for _, key in FIELDS) for r in current}) == 1,
                 f'Folge {number}: widersprüchliche Angaben zur aktuellen Datei.')
        selected.append(current[0])
    return selected


def _aggregate(rows, root, grab):
    event = {key: rows[0][key] for key in COMMON if key in rows[0]}
    event.update(sonarr_eventtype='Download', sonarr_sourcepath=str(root),
                 sonarr_sourcefolder=str(root.parent), sonarr_release_releasetype='SeasonPack',
                 sonarr_release_title=root.name, sonarr_episodefile_count=str(len(rows)),
                 sonarr_episodefile_seasonnumber=rows[0][F + 'seasonnumber'])
    for field in ('sonarr_release_indexer', 'sonarr_release_quality'):
        values = {row[field] for row in [*rows, grab or {}] if row.get(field)}
        _require(len(values) <= 1, 'Indexer oder Release-Qualität nicht eindeutig.')
        event[field] = next(iter(values), '')
    for plural, field in FIELDS:
        event[F + plural] = '|'.join(row.get(F + field, '') for row in rows)
    for field in ('episodeids', 'episodenumbers'):
        event[F + field] = ','.join(row[F + field] for row in rows)
    return event


MISSING_ROOT = 'Vollständige Sicherung des Pack-Hauptordners fehlt.'


def _capture(api, scope, directory, *, episode=False):
    marker = api.capture_marker(scope, directory)
    _require(marker.is_file() and not marker.is_symlink(),
             'Die Sicherung eines Folgenordners fehlt.' if episode else MISSING_ROOT)
    try:
        manifest = json.loads(marker.read_text(encoding='utf-8'))
        _require(isinstance(manifest.get('files'), list), 'Ungültige Dateiliste der Extras-Sicherung.')
        records = api.capture_records(scope, directory)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise _Rejected('Dateiliste oder Prüfsummen der Extras-Sicherung ungültig.') from None
    _require(records is not None, 'Unvollständige Sicherung eines Folgenordners.' if episode
             else 'Keine vollständige Sicherung des Pack-Hauptordners.')
    _require(all(scope in p.parents and '..' not in p.parts and p.suffix.lower() in api.EXTRA_EXTS
                 for p, _, _ in records), 'Extra liegt außerhalb des geprüften Ordners.')
    return records


def _extras(api, root, directory, *, episode_groups=None):
    _require(directory.is_dir() and directory.resolve() == directory, 'Extras-Sicherung fehlt.')
    if episode_groups is None:
        records = _capture(api, root, directory)
    else:
        # A corrupt or redirected root manifest is never a missing one. Do not
        # scan a potentially reused download path or manufacture a root marker.
        _require(not os.path.lexists(api.capture_marker(root, directory)),
                 'Sicherung des Hauptordners vorhanden. Bitte den normalen Testlauf verwenden.')
        folders = {Path(row[F + 'sourcepath']).parent for group in episode_groups.values() for row in group}
        _require(len(folders) == len(episode_groups) and all(f.parent == root for f in folders),
                 'Pro Folge wird ein eigener Ordner direkt unter dem Staffelordner benötigt.')
        records = [item for folder in sorted(folders)
                   for item in _capture(api, folder, directory, episode=True)]
        _require(set(directory.glob('*.capture')) == {api.capture_marker(f, directory) for f in folders},
                 'Die Sicherung enthält weitere, nicht zugeordnete Ordner.')
    # extras_for() reads every JSON in this job, including any from an earlier import.
    _require(len(records) == len({p for p, _, _ in records}) == len(list(directory.glob('*.json'))),
             'Extras passen nicht zur vollständigen Pack-Sicherung.')
    return records


def _saved_imports(config, spool):
    spool = _absolute(spool)
    _require(spool.parent.name == '_events' and spool.parent.parent == Path(config['TRANSIT_BASE']),
             'Auftragsverzeichnis gehört nicht zum Transit.')
    first = _read(spool / 'latest-event.json')
    _require(not first.get(F + 'paths'), 'Abschlussmeldung bereits vorhanden.')
    sid, download = first['sonarr_series_id'], first['sonarr_download_id']
    identity = hashlib.sha256(f'sonarr\n{sid}\n{download}'.encode()).hexdigest()
    _require(download and _positive(sid) and spool.name == identity
             and _positive(first[F + 'seasonnumber']), 'Ungültige Auftrags- oder Staffelzuordnung.')
    events = [_read(path) for path in sorted(spool.glob('import-*.json'))]
    _require(first in events, 'Letzte Einzelmeldung nicht im Auftragsarchiv gefunden.')
    grab_path = spool / 'grab.json'
    grab = _read(grab_path) if os.path.lexists(grab_path) else None
    return first, events, grab, _absolute(first['sonarr_series_path'])


def _episodes(config, sid, api):
    url = config['SONARR_URL'].rstrip('/') + '/api/v3/episode?' + urlencode({'seriesId': sid})
    return api.http_json(url, headers={'X-Api-Key': config['SONARR_API_KEY']})


def ignored_nfo_plan(config, spool, api):
    """Bind snapshots to current episodes without requiring a complete season or import history."""
    first, events, grab, series = _saved_imports(config, spool)
    sid, season = first['sonarr_series_id'], int(first[F + 'seasonnumber'])
    blackhole = first.get('sonarr_download_client_type', '').lower() == 'usenet blackhole'
    root = _pack_root(config, first, grab, season, blackhole) if blackhole or grab else None
    base, directory = spool.parent.parent, spool / 'extras'
    _require(directory.is_dir() and directory.resolve() == directory and
             not (base.is_relative_to(series) or series.is_relative_to(base)), 'Unsicherer Sicherungs- oder Serienordner.')
    groups = _groups(events, root, series, local_only=True)
    # A previous import at the same library path may since have been upgraded.
    episodes = _episodes(config, sid, api)
    _require(isinstance(episodes, list), 'Ungültige Episodenliste von Sonarr.')
    rows = _select(groups, [e for e in episodes if str(e['id']) in groups], season, sid)
    dest = api.destination(series, {F + 'paths': '|'.join(r[F + 'path'] for r in rows)})
    folders = {}
    for row in rows:
        src, dst = Path(row[F + 'sourcepath']), Path(row[F + 'path'])
        parent = root or src.parent
        _require(src.suffix.lower() == dst.suffix.lower() and dst.stat().st_size > 0
                 and all(not (parent.is_relative_to(other) or other.is_relative_to(parent))
                         for other in (series, base)),
                 'Ungültige Episode oder überlappende Ordner.')
        stems = folders.setdefault(src.parent, set())
        _require(src.stem.casefold() not in stems, 'Doppelte Episodenquelle.')
        stems.add(src.stem.casefold())

    # Only use manifests for the pack and its imported episode folders. Never rescan a download.
    scopes = set(folders) | ({root} if root else set())
    files = {}
    seen = set()
    for scope in sorted(scopes):
        for original, snapshot, digest in api.capture_records(scope, directory, nfos_only=True) or ():
            if original.parent not in scopes or original in seen:
                continue
            _require(scope in original.parents and '..' not in original.parts, 'NFO außerhalb der Sicherung.')
            if any(part.casefold() in ('sample', 'samples') for part in original.parent.parts):
                continue
            # A lone file in a shared folder is not proof of ownership.
            stem = original.stem.casefold()
            if stem not in folders.get(original.parent, ()) and not (
                    root and stem == original.parent.name.casefold()):
                continue
            if not api.usable_nfo(snapshot.read_bytes()):
                continue
            name = api.safe_part(original.name)
            _require(name.casefold() not in files, 'Mehrere NFOs mit demselben Zielnamen.')
            files[name.casefold()] = Path(name), snapshot, digest
            seen.add(original)
    return dest, list(files.values())


def reconstruct(config, spool, api, *, episode_captures=False):
    """Validate a saved pack using only local snapshots and Sonarr GETs. Never submit."""
    try:
        first, events, grab, series = _saved_imports(config, spool)
        sid, download = first['sonarr_series_id'], first['sonarr_download_id']
        season = int(first[F + 'seasonnumber'])
        client = first['sonarr_download_client_type'].lower()
        blackhole = client == 'usenet blackhole'
        _require(not episode_captures or blackhole, 'Folgenordner sind nur für Usenet Blackhole zulässig.')
        _require(blackhole or client in ('sabnzbd', 'nzbget', 'qbittorrent'), 'Unbekannter Download-Client.')
        root = _pack_root(config, first, grab, season, blackhole)
        _require(not any(a == b or a in b.parents or b in a.parents for a, b in
                         ((root, series), (root, spool.parent.parent), (series, spool.parent.parent))),
                 'Download, Serie und Transit überlappen.')
        groups = _groups(events, root, series)
        records = _extras(api, root, spool / 'extras', episode_groups=groups if episode_captures else None)
        extras = sum(p.suffix.lower() != '.nfo' or api.usable_nfo(snapshot.read_bytes())
                     for p, snapshot, _ in records)
        episodes = _episodes(config, sid, api)
        rows = _select(groups, episodes, season, sid)
        event = _aggregate(rows, root, grab)
        history = [r for r in api.history(config, download) if r.get('downloadId') == download]
        _require(all(str(r.get('seriesId', sid)) == sid for r in history), 'Fremde Serie in der Historie.')
        # Verify the episode-to-file binding as well as the set of imported paths.
        imports = {(str(r['episodeId']), api.data_value(r, 'droppedPath'), api.data_value(r, 'importedPath'))
                   for r in history if r.get('eventType') == 'downloadFolderImported'}
        _require(imports == {(r[F + 'episodeids'], r[F + 'sourcepath'], r[F + 'path']) for r in rows},
                 'Importhistorie stimmt nicht mit den Folgen und Dateipfaden überein.')
        if not blackhole:
            _require({str(r['episodeId']) for r in history if r.get('eventType') == 'grabbed'} == set(groups),
                     'Grab-Historie enthält nicht genau die reguläre Staffel.')
        try:
            api.make_plan(event, history, set(groups) if blackhole else None)
            dest = api.destination(series, event)
        except ValueError:
            raise _Rejected('Folgendateien fehlen, sind ungültig oder keinem gemeinsamen Ziel zugeordnet.') from None
        videos = [Path(row[F + 'path']).stat() for row in rows]
        device = spool.stat().st_dev
        _require(all(v.st_size > 0 and v.st_dev == device for v in videos)
                 and len({v.st_ino for v in videos}) == len(rows),
                 'Videodateien leer, mehrfach verknüpft oder auf anderem Dateisystem.')
        event.update(sonarr_destinationpath=str(dest), sonarr_destinationfolder=str(series))
        info = dict(title=first.get('sonarr_series_title') or series.name, release=root.name,
                    season=season, expected=len(groups),
                    scene=sum(e.get('sceneSeasonNumber') == season for e in episodes),
                    videos=len(rows), duplicates=len(events) - len(rows), extras=extras)
        if episode_captures:
            # Bind a manual test to the exact Sonarr associations, current media
            # files, and validated extras (including any filtered out later).
            proof = [event, [(v.st_dev, v.st_ino, v.st_size, v.st_mtime_ns) for v in videos],
                     sorted((str(p), digest) for p, _, digest in records)]
            info['episodeProof'] = hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()
        return event, info
    except _Rejected:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, HTTPException, RuntimeError) as error:
        # Network exceptions may contain credentials, paths or query strings.
        raise ValueError(f'Packdaten, Sicherung oder Sonarr-Abfrage ungültig ({type(error).__name__}).') from None

import os
import json
import hashlib
from pathlib import Path
import shutil
import stat
import sys
import tempfile

# Only library metadata and subtitles belong in Transit. Samples, SFV/RAR and
# other release extras are deliberately excluded.
EXTS = {'.nfo', '.srt', '.vtt', '.idx', '.sub', '.ass', '.ssa', '.sup', '.ifo'}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def source_scope(source, event):
    """Only a confirmed release directory may be scanned recursively."""
    original = Path(event.get('radarr_moviefile_sourcepath', ''))
    # Radarr may already have moved the video. Only its path is needed.
    require(original.is_absolute() and original.parent == source and original.suffix.lower() in {'.mkv', '.mp4'}
            and not original.name.startswith('.') and not original.is_symlink(),
            'Originalvideo fehlt oder passt nicht zum Quellordner')
    # A client may supply the category name itself as its release title.
    folder = source.name.casefold()
    if folder in {'movies', 'films', 'filme', 'downloads', 'complete'}:
        return 'shared'
    if event.get('radarr_download_client_type', '').casefold() in {'usenet blackhole', 'usenetblackhole'}:
        base = event.get('RADARR_BLACKHOLE_BASE')
        if base:
            root = Path(base)
            require(root.is_absolute() and root != root.parent and root.resolve() == root,
                    'Unsicherer RADARR_BLACKHOLE_BASE')
            if source == root:
                return 'shared'
            if source.parent == root:
                return 'release'
    names = {original.stem.casefold()}
    for key in ('radarr_moviefile_scenename', 'radarr_release_title', 'radarr_download_client_release_title'):
        if event.get(key):
            names.add(event[key].casefold())
    return 'release' if folder in names else 'unknown'

def matches_video(path, video):
    stem, name = video.stem.casefold(), path.stem.casefold()
    if name == stem:
        return True
    if path.suffix.lower() == '.nfo' or not name.startswith((stem + '.', stem + '_')):
        return False
    # Split only the tags (.de.forced or _ger_forced), never the movie stem.
    tags = name[len(stem) + 1:].replace('_', '.').split('.')
    return all(tag in {'de', 'deu', 'ger', 'german', 'en', 'eng', 'english',
                       'forced', 'default', 'sdh', 'cc', 'hi', 'full'} for tag in tags)

def scan(root, single_video=None, *, scope='release'):
    result = []
    others = []
    allow_subs = False
    if single_video and scope == 'unknown':
        from radarr_release import full_release
        allow_subs = full_release(single_video.parent.name)
    def fail(error):
        raise error
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        if single_video:
            # An unconfirmed release may contain Subs right beside the MKV.
            # Never descend from a shared download root or below Subs itself.
            if allow_subs and Path(directory) == root:
                dirs[:] = [name for name in dirs if name.casefold() == 'subs']
                require(len(dirs) <= 1, 'Mehrdeutige Schreibweise des Untertitelordners Subs.')
            else:
                dirs.clear()
            # Film_ger.sub could also belong to a neighbouring Film_ger.mkv.
            others.extend(p for p in map(Path, names) if p.suffix.lower() in {'.mkv', '.mp4'}
                          and Path(directory)/p != single_video)
        require(not any((Path(directory)/d).is_symlink() for d in dirs), 'Symlink im Extras-Verzeichnis')
        for name in names:
            p = Path(directory)/name
            if p.suffix.lower() in EXTS:
                if single_video:
                    if p.parent != root and p.suffix.lower() == '.nfo':
                        continue
                    if not matches_video(p, single_video):
                        continue
                    require(not any(matches_video(p, other) for other in others),
                            'Begleitdatei passt zu mehreren Videos: ' + name)
                require(p.is_file() and not p.is_symlink(), 'Extra ist keine reguläre Datei')
                result.append(p)
    if single_video:
        require(sum(p.suffix.lower() == '.nfo' for p in result) <= 1,
                'Mehrere gleichnamige NFOs zur Einzeldatei')
    return result

def validate_roots(source, dest):
    require(source.is_dir() and dest.is_dir(), 'Quell- oder Filmordner fehlt; keine NFO gelöscht')
    require(source.is_absolute() and dest.is_absolute() and source.resolve() == source and dest.resolve() == dest,
            'Quell- oder Zielpfad wird umgeleitet')
    require(source != dest and source not in dest.parents and dest not in source.parents,
            'Quelle und Ziel überlappen')
    require(source.parent != source and dest.parent != dest, 'Wurzelverzeichnis nicht erlaubt')

def undo_subtitle(target, identity, value):
    """Revert only a link created by this import, never a later replacement."""
    try:
        if target.resolve() == target and os.path.samestat(identity, target.lstat()) and digest(target) == value:
            target.unlink()
    except FileNotFoundError:
        pass

def sync(source, dest, manifest, video=None, *, scope='release', single_video=None, subtitle_rollback=None):
    source, dest = Path(source), Path(dest)
    validate_roots(source, dest)
    current = scan(source, single_video, scope=scope)
    if subtitle_rollback is not None:
        # A separate, rollback-capable operation owns the duplicate NFOs.
        current = [p for p in current if p.suffix.lower() != '.nfo']
        previous = []
    else:
        previous = [p for p in scan(dest) if p.suffix.lower() == '.nfo']
    previous_hashes = {p: digest(p) for p in previous}
    entries = []
    for file in current:
        rel = file.relative_to(source)
        require(not any(part.startswith('.') or '\\' in part or any(ord(c)<32 for c in part) for part in rel.parts),
                'Unsicherer Extras-Dateiname')
        target = dest/rel
        require(target.resolve() == target and not target.is_symlink(), 'Ziel wird umgeleitet')
        require(not target.exists() or target.is_file(), 'Ziel ist keine Datei')
        value = digest(file)
        if target.exists() and file.suffix.lower() != '.nfo':
            require(digest(target) == value, 'Namenskonflikt mit anderem Inhalt: ' + str(rel))
        entries.append((file, rel, target, value))
    # Stage every current extra on the destination filesystem before changing NFOs.
    with tempfile.TemporaryDirectory(prefix='.radarr-extras-', dir=dest) as temp:
        stage = Path(temp)
        for file, rel, target, value in entries:
            copy = stage/rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, copy)
            copy.chmod(0o644)
            require(digest(copy) == value and digest(file) == value, 'Quelle während Sicherung verändert')
        for file, rel, target, value in entries:
            target.parent.mkdir(parents=True, exist_ok=True)
            require(target.resolve() == target and not target.is_symlink(), 'Ziel wurde umgeleitet')
            if target in previous_hashes:
                require(digest(target) == previous_hashes[target], 'Alte NFO zwischenzeitlich verändert')
            if file.suffix.lower() == '.nfo':
                os.replace(stage/rel, target)
            elif not target.exists():
                os.link(stage/rel, target)
                if subtitle_rollback is not None:
                    subtitle_rollback.callback(undo_subtitle, target, (stage/rel).stat(), value)
            require(digest(target) == value, 'Übernahme nicht verifiziert')
        if subtitle_rollback is not None:
            return  # The caller writes the complete manifest after staging.
        keep = {target for _, _, target, _ in entries}
        has_nfo = any(target.suffix.lower() == '.nfo' for target in keep)
        if not has_nfo and scope != 'release':
            keep.update(previous)
            if previous:
                print('Extras: Einzeldatei ohne passende NFO. Vorhandene NFOs bleiben erhalten.', flush=True)
        elif video and not has_nfo:
            sidecar = Path(video).with_suffix('.nfo')
            for old in previous:
                if old.parent == sidecar.parent and old.name.casefold() == sidecar.name.casefold():
                    keep.add(old)
                    print(f'Extras: NFO beim aktuellen Film erhalten (Originalname unbekannt): {old}', flush=True)
        for old in previous:
            if old not in keep:
                require(not old.is_symlink() and old.resolve() == old and digest(old) == previous_hashes[old],
                        'Alte NFO zwischenzeitlich verändert')
                old.unlink()
                print('Extras: Alte NFO entfernt: ' + str(old), flush=True)
        Path(manifest).write_text(json.dumps({'source':str(source),'destination':str(dest),
            'sourceScope':scope,
            'files':[{'path':str(target),'sha256':value} for _,_,target,value in entries]}), encoding='utf-8')
    print(f'Extras: {len(entries)} aktuelle Dateien übernommen.', flush=True)

def commit(preview, dest, manifest, video, *, subtitle_rollback=None):
    # The private preview can now include a verified srrDB replacement.
    saved = json.loads(Path(manifest).read_text(encoding='utf-8'))
    require(saved.get('destination') == str(preview) and saved.get('sourceScope') in ('release', 'shared', 'unknown'),
            'Extras-Liste passt nicht zur Vorschau')
    sync(preview, dest, manifest, video, scope=saved['sourceScope'], subtitle_rollback=subtitle_rollback)

def capture(source, dest, manifest, video, event):
    scope = source_scope(source, event)
    original = Path(event['radarr_moviefile_sourcepath']) if scope != 'release' else None
    sync(source, dest, manifest, video, scope=scope, single_video=original)

def restore_download_nfo(manifest, preview_nfo, data, event):
    """Replace only the selected, captured source of a CRC-verified NFO repair."""
    if event.get('RT_DRY_RUN') != 'false' or event.get('RT_SOURCE_KIND') not in ('usenet', 'blackhole'):
        return
    if str(preview_nfo) != event.get('RT_NFO'):
        return  # A missing NFO was supplied by srrDB. Never create it in the download.
    entries = [item for item in manifest['files'] if item['path'] == str(preview_nfo)]
    source = Path(event['radarr_moviefile_sourcefolder'])
    preview = Path(event['RADARR_EXTRAS_PREVIEW'])
    require(len(entries) == 1 and manifest['source'] == str(source) and manifest['destination'] == str(preview),
            'Download-NFO passt nicht zur Extras-Liste')
    rel = preview_nfo.relative_to(preview)
    require(rel.suffix.lower() == '.nfo' and not any(part.startswith('.') for part in rel.parts),
            'Unsicherer NFO-Pfad')
    scope = source_scope(source, event)
    require(scope == manifest['sourceScope'] and (scope == 'release' or
            (len(rel.parts) == 1 and matches_video(rel, Path(event['radarr_moviefile_sourcepath'])))),
            'Download-NFO gehört nicht eindeutig zum Film')
    target = source / rel
    require(target.resolve() == target, 'Download-NFO wird umgeleitet')
    try:
        before = target.lstat()
    except FileNotFoundError:
        print(f'srrDB: Download-NFO nicht mehr vorhanden. Keine Neuanlage unter {target}', file=sys.stderr)
        return
    validate_roots(source, Path(event['RT_BASE']))
    require(stat.S_ISREG(before.st_mode), 'Download-NFO ist keine reguläre Datei')
    # Publish a separate inode so old hardlinks and the movie/Transit copy are independent.
    stream = tempfile.NamedTemporaryFile(dir=target.parent, prefix='.arrporter-', delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        temp.chmod(before.st_mode & 0o666)
        require(digest(temp) == hashlib.sha256(data).hexdigest(), 'Kopie der Original-NFO beschädigt')
        require(target.resolve() == target and target.is_file() and not target.is_symlink()
                and digest(target) == entries[0]['sha256'] and os.path.samestat(before, target.lstat()),
                f'Download-NFO seit der Sicherung verändert: {target}')
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    print(f'srrDB: Download-NFO durch geprüftes Original ersetzt: {target}', file=sys.stderr)

if __name__ == '__main__':
    try:
        require(bool(os.environ.get('RADARR_EXTRAS_MANIFEST')), 'Nur über radarr-import-chain.sh starten')
        dest = os.environ['radarr_movie_path']
        preview = os.environ.get('RADARR_EXTRAS_PREVIEW')
        if sys.argv[1:] == ['--commit']:
            commit(os.environ['RADARR_EXTRAS_PREVIEW'], dest, os.environ['RADARR_EXTRAS_MANIFEST'],
                   os.environ.get('radarr_moviefile_path'))
        else:
            # Capture current download files even if Radarr later removes the source.
            source = Path(os.environ.get('radarr_moviefile_sourcefolder', ''))
            validate_roots(source, Path(dest))
            capture(source, preview or dest, os.environ['RADARR_EXTRAS_MANIFEST'],
                    os.environ.get('radarr_moviefile_path'), os.environ)
    except (ValueError, OSError) as error:
        raise SystemExit('ERROR: Extras: ' + str(error))

"""Link verified Sonarr sidecars without copying or overwriting existing files."""
import errno
import hashlib
import os
from pathlib import Path
import stat

VIDEO_EXTS = {'.mkv', '.mp4', '.avi', '.m4v'}


def destination(series, event):
    paths = [Path(p) for p in event['sonarr_episodefile_paths'].split('|')]
    if len(set(paths)) != len(paths) or len(paths) != int(event.get('sonarr_episodefile_count', len(paths))):
        raise ValueError('Uneindeutige Episodenliste')
    for path in paths:
        if (series not in path.parents or path.resolve() != path or not path.is_file()
                or path.suffix.lower() not in VIDEO_EXTS):
            raise ValueError('Importierte Folge fehlt oder liegt außerhalb der Serie')
    parents = {p.parent for p in paths}
    if len(parents) != 1:
        raise ValueError('Mehrere Zielordner für denselben Download. Keine Extras verlinkt.')
    return parents.pop()


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def unlink_own_link(path, identity):
    try:
        if os.path.samestat(identity, path.lstat()):
            path.unlink()
    except FileNotFoundError:
        pass


def link_extra(source, target, digest):
    """Create one exclusive link. Never chmod or write through a shared inode."""
    identity = source.lstat()
    if not stat.S_ISREG(identity.st_mode) or source.resolve() != source:
        raise ValueError(f'Unsichere Hardlink-Quelle: {source}')
    try:
        os.link(source, target, follow_symlinks=False)
    except OSError as exc:
        reason = ('unterschiedliche Dateisysteme oder Mounts' if exc.errno == errno.EXDEV
                  else exc.strerror or str(exc))
        raise ValueError(f'Hardlink nicht möglich ({reason}): {source} -> {target}. Keine Kopie angelegt.') from exc
    try:
        if (target.resolve() != target or not os.path.samestat(identity, target.lstat())
                or checksum(target) != digest):
            raise ValueError(f'Hardlink-Prüfung fehlgeschlagen: {target}')
    except (OSError, ValueError):
        unlink_own_link(target, identity)
        raise
    return identity


def publish(dest, files, dry_run):
    # Check every target before writing any file, including both halves of IDX/SUB.
    pending = []
    targets = set()
    for relative, snapshot, digest in files:
        target = dest / relative
        if (relative.is_absolute() or dest not in target.parents or target.resolve() != target
                or target.is_symlink() or any(p.startswith('.') for p in relative.parts)):
            raise ValueError('Unsicheres Extras-Ziel: ' + str(relative))
        if target in targets or not snapshot.is_file() or snapshot.resolve() != snapshot or checksum(snapshot) != digest:
            raise ValueError('Uneindeutiges Ziel oder veränderte Extras-Sicherung: ' + str(relative))
        targets.add(target)
        device = dest.stat().st_dev
        for parent in reversed(relative.parents):
            path = dest / parent
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                raise ValueError('Ungültiger Extras-Unterordner: ' + str(parent))
            if path.exists():
                device = path.stat().st_dev
        if target.exists():
            if not target.is_file() or checksum(target) != digest:
                raise ValueError('Namenskonflikt im Serienordner: ' + str(relative))
        else:
            if snapshot.stat().st_dev != device:
                raise ValueError(f'Hardlink nicht möglich, unterschiedliche Dateisysteme: {snapshot} -> {target}')
            pending.append((target, snapshot, digest))
    if any(parent in targets for target in targets for parent in target.parents):
        raise ValueError('Datei-/Ordnerkonflikt bei den Extras im Serienordner')
    if dry_run:
        return len(pending)
    linked = []
    try:
        for target, snapshot, digest in pending:
            for parent in reversed(target.relative_to(dest).parents):
                directory = dest / parent
                if not directory.exists():
                    try:
                        directory.mkdir()
                    except FileExistsError:
                        pass  # Another episode may have created the same Subs directory.
                    else:
                        directory.chmod(0o755)
                if not directory.is_dir() or directory.is_symlink() or directory.resolve() != directory:
                    raise ValueError('Ungültiger Extras-Unterordner: ' + str(parent))
            linked.append((target, link_extra(snapshot, target, digest)))
    except (OSError, ValueError):
        for target, identity in reversed(linked):
            unlink_own_link(target, identity)
        raise
    return len(pending)

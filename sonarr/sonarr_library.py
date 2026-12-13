"""Publish Sonarr sidecars without replacing library files or linking to the download."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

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
        raise ValueError('Mehrere Zielordner für denselben Download. Keine Extras kopiert.')
    return parents.pop()


def publish(dest, files, dry_run):
    # Check every target before writing any file, including both halves of IDX/SUB.
    pending = []
    for relative, snapshot, digest in files:
        target = dest / relative
        if dest not in target.parents or target.resolve() != target or target.is_symlink():
            raise ValueError('Unsicheres Extras-Ziel: ' + str(relative))
        for parent in relative.parents:
            path = dest / parent
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                raise ValueError('Ungültiger Extras-Unterordner: ' + str(parent))
        if target.exists():
            if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError('Namenskonflikt im Serienordner: ' + str(relative))
        else:
            pending.append((target, snapshot, digest))
    if dry_run:
        return len(pending)
    for target, snapshot, digest in pending:
        for parent in reversed(target.relative_to(dest).parents):
            directory = dest / parent
            if not directory.exists():
                directory.mkdir(exist_ok=True)
                directory.chmod(0o755)
        # A temporary copy on the target filesystem supports cross-device imports.
        # link() publishes the complete file exclusively, even with concurrent jobs.
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.arrporter-', delete=False) as stream:
            tmp = Path(stream.name)
        try:
            shutil.copyfile(snapshot, tmp)
            if hashlib.sha256(tmp.read_bytes()).hexdigest() != digest:
                raise ValueError('Extras-Kopie stimmt nicht mit Sicherung überein')
            tmp.chmod(0o644)
            os.link(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    return len(pending)

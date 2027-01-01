"""Install one verified NFO in place of captured duplicates, without writing through hardlinks."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat
import tempfile


def _check(ok, message):
    if not ok:
        raise ValueError('srrDB: ' + message)


def _identity(path, allowed):
    """Check both the opened file and its directory entry against the capture."""
    _check(path.resolve() == path, 'Umgeleiteter NFO-Pfad.')
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None
    _check(stat.S_ISREG(before.st_mode), 'Keine reguläre NFO-Datei.')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        _check(os.path.samestat(before, os.fstat(stream.fileno())), 'NFO während der Prüfung ausgetauscht.')
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    _check(digest in allowed and os.path.samestat(before, path.lstat()), 'NFO seit der Sicherung verändert.')
    return before


def _same(path, identity):
    try:
        return path.resolve() == path and os.path.samestat(identity, path.lstat())
    except FileNotFoundError:
        return False


@contextmanager
def repair_nfos(root: Path, candidates: dict[Path, str], target: Path, data: bytes, *,
                link: Path | None = None, dry_run=False, source=False):
    """Keep the original inodes recoverable until the caller has finished staging.

    The caller supplies only this import's captured paths, never a directory scan.
    A download gets an independent file. A library may link an existing snapshot.
    """
    folder = target.parent
    _check(root.is_absolute() and root != root.parent and root.resolve() == root
           and (root.is_dir() or (source and not root.exists())), 'Unsicherer NFO-Basisordner.')
    _check(len(candidates) >= 2 and data, 'Unvollständiger NFO-Ersatzplan.')
    for path in (*candidates, target):
        _check(path.parent == folder and root in path.parents and path.suffix.lower() == '.nfo'
               and not any(p.startswith('.') or '\\' in p or not p.isprintable()
                           for p in path.relative_to(root).parts), 'Unsicherer NFO-Pfad.')
    _check(not source or link is None, 'Download-NFO muss unabhängig bleiben.')
    digest = hashlib.sha256(data).hexdigest()
    previous = {}
    allowed = {}
    for path in dict.fromkeys((*candidates, target)):
        allowed[path] = {candidates[path]} if path in candidates else set()
        if path == target and not source:
            allowed[path].add(digest)  # A previous library publication may already match.
        identity = _identity(path, allowed[path])
        if identity:
            previous[path] = identity
    if source and not previous:
        yield  # The client already removed the release. Never recreate it.
        return
    _check(not source or previous.keys() == candidates.keys(), 'Download-NFOs nur teilweise vorhanden.')
    if link is not None:
        _check(link.is_absolute() and link not in allowed, 'Ungültige NFO-Sicherung.')
        verified = _identity(link, {digest})
        _check(verified is not None or dry_run, 'NFO-Sicherung fehlt.')
    if dry_run:
        yield
        return

    folder.mkdir(parents=True, exist_ok=True)
    _check(folder.resolve() == folder, 'Umgeleiteter NFO-Ordner.')
    work = Path(tempfile.mkdtemp(prefix='.arrporter-nfo-', dir=folder))
    staged = work / 'original'
    saved = {}
    published = None
    try:
        if source and digest in candidates.values():
            # Keep the verified download inode even when only a numbered copy
            # matched. Never select by name alone or write through old links.
            original = target if candidates.get(target) == digest else next(
                path for path, value in candidates.items() if value == digest)
            os.link(original, staged, follow_symlinks=False)
        elif link is None:
            with staged.open('xb') as stream:
                stream.write(data)
            staged.chmod((next(iter(previous.values())).st_mode & 0o666) if source else 0o644)
        else:
            os.link(link, staged, follow_symlinks=False)
            _check(_same(staged, verified), 'NFO-Hardlink nicht verifiziert.')
        ready = _identity(staged, {digest})
        _check(ready is not None, 'Geprüfte Original-NFO fehlt.')
        # Make recovery links before touching any existing entry. A failed
        # validation or link leaves every original filename in place.
        for index, (path, identity) in enumerate(previous.items()):
            backup = work / str(index)
            os.link(path, backup, follow_symlinks=False)
            saved[path] = backup
            _check(_same(backup, identity), 'NFO vor der Sicherung ausgetauscht.')
        for path, identity in previous.items():
            _check(_same(path, identity) and _identity(path, allowed[path]), 'NFO vor der Übernahme verändert.')
        changed = []
        try:
            if target not in previous:
                os.link(staged, target, follow_symlinks=False)  # Exclusive if the name is new.
            elif not _same(target, ready):
                _check(_same(target, previous[target]), 'NFO vor der Übernahme verändert.')
                os.replace(staged, target)
            published = ready
            _check(_same(target, ready), 'Original-NFO nicht übernommen.')
            for path, identity in previous.items():
                if path != target:
                    _check(_same(path, identity) and _identity(path, allowed[path]), 'NFO vor der Bereinigung verändert.')
                    path.unlink()
                    changed.append(path)
            yield
        except BaseException:
            # Never overwrite a foreign file that appeared during the import.
            try:
                for path in changed:
                    os.link(saved[path], path, follow_symlinks=False)
                if published is not None:
                    _check(_same(target, published), 'Original-NFO zwischenzeitlich ausgetauscht.')
                    if target in saved:
                        os.replace(saved[target], target)
                    else:
                        target.unlink()
            except (OSError, ValueError) as error:
                saved.clear()  # Keep recovery links for manual inspection.
                raise ValueError(f'srrDB: NFO-Wiederherstellung unvollständig. Sicherung unter {work}') from error
            raise
    finally:
        staged.unlink(missing_ok=True)
        for backup in saved.values():
            backup.unlink(missing_ok=True)
        if not any(work.iterdir()):
            work.rmdir()

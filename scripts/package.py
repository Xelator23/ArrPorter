#!/usr/bin/env python3
"""Build reproducible Linux packages exclusively from an audited Git tree."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
UI_FILES = {
    'sonarr/recovery_ui.py', 'sonarr/ui_settings.py', 'sonarr/ui_activity.py',
    'sonarr/ui_sources.py', 'sonarr/ui_logs.py', 'sonarr/ui_radarr.py', 'scripts/prepare-ui.sh',
    'sonarr/ui_media.py', 'sonarr/ui_profiles.py', 'sonarr/ui_services.py', 'sonarr/ui_srrdb.py',
}
CORE = {'README.md', 'CHANGELOG.md', 'VERSION', 'arrporter.conf.example',
        'assets/arrporter-banner.png', 'assets/arrporter-logo.png', 'assets/arrporter-icon.png'}
FORMATS = ('scripts', 'unraid', 'compose', 'uv')


def include(name, target):
    path = PurePosixPath(name)
    if name in CORE or path.parts[0] == 'docs' and path.suffix == '.md':
        return True
    if name in UI_FILES or name.startswith('sonarr/web/'):
        return target != 'scripts'
    if name in ('Dockerfile', '.dockerignore', 'scripts/publish_hooks.py', 'scripts/docker-entrypoint.sh'):
        return target in ('compose', 'unraid')
    if name in ('deploy/unraid/ArrPorter.xml', 'deploy/unraid/install.sh'):
        return target == 'unraid'
    if name in ('deploy/compose.env.example', 'compose.yaml'):
        return target == 'compose'
    if name == 'deploy/uv/arrporter.service.example':
        return target == 'uv'
    if path.name.startswith(('test-', 'test_', 'test.')) or name == 'scripts/package.py':
        return False
    return (path.parts[0] in ('radarr', 'sonarr', 'scripts', 'upload_cleanup')
            and (path.suffix in ('.sh', '.py', '.awk') or path.name.endswith(('.conf.example', '.json.example'))))


def package(out):
    snapshot = subprocess.check_output(['git', 'archive', '--format=tar', 'HEAD'], cwd=ROOT)
    files = {}
    with tarfile.open(fileobj=io.BytesIO(snapshot)) as archive:
        for member in archive:
            if member.isfile():
                files[member.name] = archive.extractfile(member).read()
    version = files['VERSION'].decode().strip()
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
        raise SystemExit('Invalid VERSION')
    for path in ('compose.yaml', 'deploy/unraid/ArrPorter.xml'):
        if b'ghcr.io/xelator23/arrporter:latest' not in files[path]:
            raise SystemExit(f'Check container image in {path}')
    out.mkdir(parents=True, exist_ok=True)
    sums = []
    for target in FORMATS:
        name = f'ArrPorter-v{version}-{target}.tar.gz'
        with (out / name).open('wb') as stream, gzip.GzipFile(filename='', fileobj=stream, mode='wb', mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode='w') as archive:
                for key in sorted(files):
                    if not include(key, target):
                        continue
                    if key.endswith(('.conf', '.key', '.env', '.log', '.pem', '.json')):
                        raise SystemExit('Private file type detected')
                    item = tarfile.TarInfo('arrporter/' + key)
                    item.size = len(files[key])
                    item.mode = 0o755 if key.endswith('.sh') else 0o644
                    archive.addfile(item, io.BytesIO(files[key]))
        sums.append(hashlib.sha256((out / name).read_bytes()).hexdigest() + '  ' + name)
    (out / 'SHA256SUMS').write_bytes(('\n'.join(sums) + '\n').encode())
    print('\n'.join(sums))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    package(parser.parse_args().out)

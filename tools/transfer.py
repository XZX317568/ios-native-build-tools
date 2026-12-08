"""Streaming, verified draft-release file transport (Python standard library)."""
import hashlib
import json
import re
import shutil
import tarfile
from pathlib import Path, PurePosixPath

PART_BYTES = 1024 ** 3  # Below GitHub's per-release-asset size limit.
SCENES = {'Assets/Scenes/Menu.unity', 'Assets/Scenes/Main.unity', 'Assets/Scenes/Tutorial.unity'}

def validate_export(root):
    root = Path(root)
    report = json.loads((root / 'schedule-i-export.json').read_text(encoding='utf-8-sig'))
    if report.get('exportCompleted') is not True or report.get('errors') != 0:
        raise ValueError('Input requires a successful Unity export receipt')
    if set(report.get('scenes', [])) != SCENES:
        raise ValueError('Input must contain the full game scene set')
    if not (root / 'Unity-iPhone.xcodeproj/project.pbxproj').is_file():
        raise ValueError('Xcode project is missing')
    return report

def validate_native_check(root):
    root = Path(root).resolve()
    files = json.loads((root / 'check-files.json').read_text()).get('files', [])
    if not files:
        raise ValueError('Native check requires source files')
    sources = []
    for name in files:
        path = (root / name).resolve()
        if not path.is_relative_to(root) or path.suffix != '.mm' or not path.is_file():
            raise ValueError('Native check source must be a local Objective-C++ file')
        sources.append(path)
    return sources

def split(source, folder, prefix, part_bytes=PART_BYTES):
    source, folder = Path(source), Path(folder)
    if not re.fullmatch(r'[a-z0-9-]+', prefix) or part_bytes <= 0:
        raise ValueError('Invalid transfer part settings')
    rows = []
    with source.open('rb') as stream:
        while True:
            first = stream.read(min(part_bytes, 1024 ** 2))
            if not first:
                break
            name = f'{prefix}-{len(rows):04d}.part'
            digest, size = hashlib.sha256(), 0
            with (folder / name).open('xb') as output:
                chunk = first
                while chunk:
                    output.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                    chunk = stream.read(min(1024 ** 2, part_bytes - size)) if size < part_bytes else b''
            rows.append({'name': name, 'bytes': size, 'sha256': digest.hexdigest()})
    if not rows:
        raise ValueError('Empty transfer input')
    return {'format': 1, 'bytes': sum(row['bytes'] for row in rows), 'parts': rows}

def validate_parts(manifest):
    rows = manifest.get('parts', [])
    if manifest.get('format') != 1 or not rows:
        raise ValueError('Unsupported or empty transfer manifest')
    seen = set()
    for row in rows:
        name = row['name']
        if not re.fullmatch(r'[a-z0-9-]+-[0-9]{4}\.part', name) or name in seen:
            raise ValueError('Invalid or duplicate transfer part')
        if not isinstance(row['bytes'], int) or not 0 < row['bytes'] <= PART_BYTES:
            raise ValueError('Invalid transfer part size')
        if not re.fullmatch(r'[0-9a-f]{64}', row['sha256']):
            raise ValueError('Invalid transfer digest')
        seen.add(name)
    if sum(row['bytes'] for row in rows) != manifest.get('bytes'):
        raise ValueError('Transfer total does not match parts')
    return rows

def join(folder, manifest, target):
    folder, target = Path(folder), Path(target)
    rows = validate_parts(manifest)
    partial = target.with_name(target.name + '.partial')
    if target.exists():
        raise FileExistsError(target)
    with partial.open('xb') as output:
        for row in rows:
            size, digest = 0, hashlib.sha256()
            with (folder / row['name']).open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 ** 2), b''):
                    size += len(chunk)
                    if size > row['bytes']:
                        raise ValueError('Transfer part exceeds expected size')
                    digest.update(chunk)
                    output.write(chunk)
            if size != row['bytes'] or digest.hexdigest() != row['sha256']:
                raise ValueError('Transfer part failed integrity check')
    partial.rename(target)

def extract(archive, destination):
    destination = Path(destination)
    destination.mkdir(exist_ok=False)
    with tarfile.open(archive, 'r:gz') as bundle:
        for entry in bundle:
            path = PurePosixPath(entry.name)
            if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] != 'export' or '\\' in entry.name:
                raise ValueError('Archive path leaves the export directory')
            if not (entry.isfile() or entry.isdir()):
                raise ValueError('Unsupported archive entry type')
            if entry.isfile() and shutil.disk_usage(destination).free < entry.size + 3 * 1024 ** 3:
                raise ValueError('Insufficient disk reserve to extract input')
            bundle.extract(entry, destination, filter='data')
    return destination / 'export'

def require_draft(release):
    if release.get('draft') is not True:
        raise ValueError('Only unpublished draft releases are accepted')
    return release

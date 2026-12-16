#!/usr/bin/env python3
"""Build the offline Windows executable from the portable package and reviewed demo."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
# Direct execution and unittest discovery both use the same local project modules.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from project import Project, atomic_json, read_json
from tools.portable import checked_file, check_pe, member_path, require, MODULES

SCENES = ('01-Pasture', '02-Under-tree', '03-Fence')


def assemble_demo(source: Path, reviewed: Path, destination: Path,
                  expected=(30, 258)) -> tuple[int, int]:
    """Copy reviewed scenes into one project with collision-free flat filenames."""
    require(not destination.exists(), 'Demo output must be new')
    destination.mkdir()
    for folder in ('images_fixed', 'images_original', 'annotations', 'exports'):
        (destination / folder).mkdir()
    frames, total_masks, size = [], 0, None
    for scene in SCENES:
        origin, reference = source / scene, reviewed / scene
        require(checked_file(origin / 'project.json') == checked_file(reference / 'project.json'),
                f'Unreviewed manifest: {scene}')
        manifest = read_json(origin / 'project.json')
        project = Project.open(origin)
        size = project.size if size is None else size
        require(size == project.size, 'Scene image sizes differ')
        for index, raw in enumerate(manifest['frames']):
            record = copy.deepcopy(raw)
            polygons = project.load(index)
            require(project.frames[index]['status'] == 'accepted', 'Demo must be accepted')
            require(checked_file(origin / raw['annotation']) == checked_file(reference / raw['annotation']),
                    f'Unreviewed annotation: {scene}/{raw["annotation"]}')
            for key, folder in (('original', 'images_original'), ('fixed', 'images_fixed'),
                                ('annotation', 'annotations')):
                name = scene + '_' + Path(raw[key]).name
                record[key] = folder + '/' + name
                target = destination / record[key]
                require(not target.exists(), f'Duplicate demo path: {record[key]}')
                target.write_bytes(checked_file(origin / raw[key]))
            # Include scene in the UI name while retaining original video provenance.
            record['name'] = scene + ' · ' + record['name']
            frames.append(record)
            total_masks += len(polygons)
    atomic_json(destination / 'project.json', {'version': 1, 'size': size, 'frames': frames})
    sources = checked_file(reviewed / SCENES[0] / 'SOURCES.md')
    require(all(checked_file(reviewed / scene / 'SOURCES.md') == sources for scene in SCENES),
            'Attributions differ; review before combining')
    (destination / 'SOURCES.md').write_bytes(sources)
    reopened = Project.open(destination)
    counts = len(reopened.frames), sum(len(reopened.load(i)) for i in range(len(reopened.frames)))
    require(counts == (len(frames), total_masks), 'Demo validation failed')
    if expected is not None:
        require(counts == expected, f'Expected demo {expected}, got {counts}')
    return counts


def payload_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    entries, seen = [], set()
    for item in archive.infolist():
        path = member_path(item.filename)
        require(path.parts[0] == 'SheepSegmentation', 'Unexpected package root')
        require(not item.is_dir(), 'Portable archive must contain files only')
        require((item.external_attr >> 16) & 0o170000 != 0o120000, 'Symlink in payload')
        require(item.filename.casefold() not in seen, 'Duplicate package path')
        seen.add(item.filename.casefold())
        entries.append(item)
    require('sheepsegmentation/sheepsegmentation.exe' in seen, 'Missing inner launcher')
    return entries


def assemble_payload(portable: Path, demo: Path, root: Path, go_license: Path,
                     output: Path) -> str:
    """Write the exact ZIP bytes hashed by the native launcher."""
    names = set()
    with zipfile.ZipFile(portable) as source, zipfile.ZipFile(
            output, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as target:
        entries = payload_members(source)
        require(source.testzip() is None, 'Corrupt portable archive')
        for item in entries:
            data = source.read(item)
            if item.filename == 'SheepSegmentation/SheepSegmentation.exe':
                check_pe(data, item.filename)
                with zipfile.ZipFile(__import__('io').BytesIO(data)) as app:
                    require(app.testzip() is None, 'Corrupt embedded application')
                    for module in MODULES:
                        require(app.read(module + '.py') == checked_file(root / (module + '.py')),
                                'Portable package is stale: ' + module)
            target.writestr(item.filename, data)
            names.add(item.filename.casefold())
        additions = [(root / 'QUICKSTART.txt', 'QUICKSTART.txt'),
                     (root / 'dataset/README.md', 'docs/DATASET.md'),
                     (root / 'dataset/frames.csv', 'docs/frames.csv'),
                     (root / 'BUILD.md', 'docs/BUILD.md'),
                     (go_license, 'licenses/Go-LICENSE.txt')]
        additions += [(file, 'demo/' + file.relative_to(demo).as_posix())
                      for file in sorted(demo.rglob('*')) if file.is_file()]
        for file, relative in additions:
            member_path(relative)
            name = 'SheepSegmentation/' + relative
            require(name.casefold() not in names, 'Duplicate payload file: ' + name)
            target.writestr(name, checked_file(file))
            names.add(name.casefold())
    return hashlib.sha256(output.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--go', type=Path, required=True)
    args = parser.parse_args()
    go = args.go.resolve(strict=True)
    require(go.is_file(), 'Go compiler not found')
    with tempfile.TemporaryDirectory(prefix='sheep-onefile-') as temporary:
        scratch = Path(temporary)
        env = {'PATH': str(go.parent) + os.pathsep + os.defpath,
               'HOME': str(scratch), 'GOCACHE': str(scratch / 'go-cache'),
               'GOTMPDIR': str(scratch), 'GO111MODULE': 'off', 'GOTOOLCHAIN': 'local',
               'GOPROXY': 'off', 'GOSUMDB': 'off', 'GOOS': 'windows', 'GOARCH': 'amd64',
               'CGO_ENABLED': '0'}
        if os.name == 'nt':
            env['SYSTEMROOT'] = os.environ.get('SYSTEMROOT', r'C:\Windows')
        goroot = subprocess.check_output([str(go), 'env', 'GOROOT'], env=env, text=True).strip()
        demo = scratch / 'demo'
        counts = assemble_demo(ROOT / 'dist/Sheep-Farm-Annotated', ROOT / 'dataset', demo)
        payload = scratch / 'payload.zip'
        digest = assemble_payload(ROOT / 'dist/SheepSegmentation-Windows-x64.zip',
                                  demo, ROOT, Path(goroot) / 'LICENSE', payload)
        native = scratch / 'launcher.exe'
        flags = f'-H=windowsgui -X main.payloadSHA={digest} -X main.payloadSize={payload.stat().st_size}'
        subprocess.run([str(go), 'build', '-trimpath', '-ldflags', flags, '-o', str(native), '.'],
                       cwd=ROOT / 'tools/launcher', env=env, check=True)
        check_pe(native.read_bytes(), 'launcher')
        dist = ROOT / 'dist'
        output = dist / 'SheepSegmentation.exe'
        require(not output.is_symlink(), 'Refusing symlink output')
        with tempfile.NamedTemporaryFile(dir=dist, suffix='.tmp', delete=False) as stream:
            staged = Path(stream.name)
            try:
                for file in (native, payload):
                    with file.open('rb') as source:
                        shutil.copyfileobj(source, stream)
            except BaseException:
                staged.unlink(missing_ok=True)
                raise
        try:
            with zipfile.ZipFile(staged) as archive:
                require(archive.testzip() is None, 'Corrupt one-file payload')
                require(len(payload_members(archive)) > 30, 'Incomplete one-file payload')
            staged.replace(output)
        finally:
            staged.unlink(missing_ok=True)
        print(output)
        print('Demo frames and masks:', *counts)
        print('Payload SHA256:', digest)
        print('EXE SHA256:', hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()

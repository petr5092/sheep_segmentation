#!/usr/bin/env python3
"""Offline Windows x64 packager. Run on macOS; never executes Windows code."""
from __future__ import annotations

import argparse
import hashlib
import io
from pathlib import Path, PurePosixPath
import shutil
import struct
import tarfile
import tempfile
import zipfile

PYTHON_SHA = '7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd'
PILLOW_SHA = '7f84204dee22a783350679a0333981df803dac21a0190d706a50475e361c93f5'
AV_SHA = '08f65c244f6101d295d0562d7fccec842322c6835559054408d5a07a47b85bd7'
LAUNCHER_SHA = '7a319ffaba23a017d7b1e18ba726ba6c54c53d6446db55f92af53c279894f8ad'
MODULES = ('main', 'editor', 'images', 'project', 'interface', 'export', 'video_import', 'gallery', 'startup')
BOOTSTRAP = r'''import os
import runpy
import sys
from pathlib import Path
# Isolated mode deliberately omits the archive from sys.path.
archive = Path(__file__).parent
sys.path.insert(0, str(archive))
runtime = archive.parent / "python"
os.environ["TCL_LIBRARY"] = str(runtime / "tcl" / "tcl8.6")
os.environ["TK_LIBRARY"] = str(runtime / "tcl" / "tk8.6")
runpy.run_module("main", run_name="__main__")
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def checked_file(path: Path, digest: str | None = None) -> bytes:
    require(path.is_file() and not path.is_symlink(), f'Not a regular input: {path}')
    data = path.read_bytes()
    if digest:
        require(hashlib.sha256(data).hexdigest() == digest, f'SHA256 mismatch: {path}')
    return data


def member_path(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    require(bool(p.parts) and not p.is_absolute() and '..' not in p.parts
            and '\\' not in name and ':' not in name, f'Unsafe archive path: {name}')
    return p


def check_pe(data: bytes, name: str) -> None:
    require(len(data) > 64 and data[:2] == b'MZ', f'Invalid PE file: {name}')
    offset = struct.unpack_from('<I', data, 60)[0]
    require(offset + 6 <= len(data) and data[offset:offset + 4] == b'PE\0\0'
            and struct.unpack_from('<H', data, offset + 4)[0] == 0x8664,
            f'Expected Windows AMD64 PE: {name}')


def unpack_runtime(data: bytes, target: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        seen = set()
        for entry in archive:
            p = member_path(entry.name)
            require(p.parts[0] == 'python', f'Unexpected runtime root: {entry.name}')
            require(entry.isdir() or entry.isfile(), f'Unsupported tar entry: {entry.name}')
            require(entry.name not in seen, f'Duplicate tar entry: {entry.name}')
            seen.add(entry.name)
            output = target.joinpath(*p.parts)
            if entry.isdir():
                output.mkdir(parents=True, exist_ok=True)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                stream = archive.extractfile(entry)
                require(stream is not None, f'Missing tar content: {entry.name}')
                with stream, output.open('xb') as destination:
                    shutil.copyfileobj(stream, destination)
    runtime = target / 'python'
    for relative in ('python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll',
                     'DLLs/_tkinter.pyd', 'DLLs/tcl86t.dll', 'DLLs/tk86t.dll',
                     'Lib/tkinter/__init__.py', 'tcl/tcl8.6/init.tcl',
                     'tcl/tk8.6/tk.tcl'):
        require((runtime / relative).is_file(), f'Runtime missing {relative}')
    for relative in ('python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll', 'DLLs/_tkinter.pyd'):
        check_pe((runtime / relative).read_bytes(), relative)
    require(not list(runtime.glob('*._pth')), 'Runtime ._pth would disable normal site-packages')
    licenses = [p for p in runtime.rglob('*')
                if p.is_file() and p.name.lower().startswith(('license', 'copying'))]
    require(bool(licenses), 'Runtime contains no license files')


def unpack_wheel(data: bytes, runtime: Path, distribution: str,
                 tag: str, required: tuple[str, ...]) -> None:
    site = runtime / 'Lib' / 'site-packages'
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        names = wheel.namelist()
        require(len(names) == len(set(names)), 'Duplicate wheel entries')
        info = distribution + '.dist-info/'
        require(info + 'METADATA' in names, f'Expected {distribution} wheel')
        tags = wheel.read(info + 'WHEEL').decode('utf-8').splitlines()
        require(f'Tag: {tag}' in tags, f'Wrong ABI/platform for {distribution}')
        require(any(n.startswith(info) and 'license' in n.lower() and not n.endswith('/')
                    for n in names), f'{distribution} license missing')
        for entry in wheel.infolist():
            p = member_path(entry.filename)
            require((entry.external_attr >> 16) & 0o170000 != 0o120000,
                    f'Wheel symlink: {entry.filename}')
            # Both pinned wheels install directly into site-packages, with no
            # startup .pth or wheel .data relocation. Reject unreviewed changes.
            require(p.suffix.lower() != '.pth' and not any(
                part.endswith('.data') for part in p.parts),
                f'Unreviewed wheel startup/relocation: {entry.filename}')
            output = site.joinpath(*p.parts)
            if entry.is_dir():
                output.mkdir(parents=True, exist_ok=True)
            else:
                content = wheel.read(entry)
                if p.suffix.lower() in ('.pyd', '.dll'):
                    check_pe(content, entry.filename)
                output.parent.mkdir(parents=True, exist_ok=True)
                with output.open('xb') as destination:
                    destination.write(content)
    for relative in required:
        require((site / relative).is_file(), f'{distribution} missing {relative}')
    if distribution.startswith('av-'):
        # av/__init__.py registers this adjacent directory with add_dll_directory.
        libraries = site / 'av.libs'
        for prefix in ('avcodec-', 'avdevice-', 'avfilter-', 'avformat-',
                       'avutil-', 'swresample-', 'swscale-'):
            require(any(libraries.glob(prefix + '*.dll')), f'Missing PyAV DLL {prefix}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--distlib', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    # Validate all inputs before creating any output.
    runtime_data = checked_file(args.cache / 'python.tar.gz', PYTHON_SHA)
    pillow_data = checked_file(args.cache / 'pillow.whl', PILLOW_SHA)
    av_data = checked_file(args.cache / 'av.whl', AV_SHA)
    launcher = checked_file(args.distlib / 'w64.exe', LAUNCHER_SHA)
    check_pe(launcher, 'distlib/w64.exe')
    launcher_license = checked_file(args.distlib / 'LICENSE.txt')
    own_launcher_license = checked_file(root / 'tools' / 'launcher-LICENSE.txt')
    require(len(launcher_license) > 100, 'Empty distlib license')
    readme = checked_file(root / 'README.md')
    sources = {name: checked_file(root / f'{name}.py') for name in MODULES}
    for name, source in sources.items():
        compile(source, f'{name}.py', 'exec')
    with tempfile.TemporaryDirectory(prefix='sheep-windows-') as scratch:
        package = Path(scratch) / 'SheepSegmentation'
        package.mkdir()
        unpack_runtime(runtime_data, package)
        unpack_wheel(pillow_data, package / 'python', 'pillow-12.2.0',
                     'cp312-cp312-win_amd64', ('PIL/_imaging.cp312-win_amd64.pyd',))
        unpack_wheel(av_data, package / 'python', 'av-19.1.0',
                     'cp312-abi3-win_amd64', ('av/__init__.py', 'av/_bundle.pyd'))
        (package / 'README.md').write_bytes(readme)
        licenses = package / 'licenses'
        licenses.mkdir()
        (licenses / 'distlib-LICENSE.txt').write_bytes(launcher_license)
        (licenses / 'launcher-LICENSE.txt').write_bytes(own_launcher_license)
        # Runtime, Pillow and PyAV license trees are retained in their original locations.
        application = io.BytesIO()
        with zipfile.ZipFile(application, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('__main__.py', BOOTSTRAP)
            for name, source in sources.items():
                archive.writestr(f'{name}.py', source)
        executable = package / 'SheepSegmentation.exe'
        executable.write_bytes(launcher + b'#!<launcher_dir>\\python\\pythonw.exe -I -B\n'
                               + application.getvalue())
        dist = root / 'dist'
        dist.mkdir(exist_ok=True)
        result = dist / 'SheepSegmentation-Windows-x64.zip'
        require(not result.is_symlink(), 'Refusing symlink output')
        staged = Path(scratch) / result.name
        with zipfile.ZipFile(staged, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(package.rglob('*')):
                if file.is_file():
                    archive.write(file, file.relative_to(package.parent))
        # Copy to a temporary file on the destination filesystem, then atomically replace.
        with tempfile.NamedTemporaryFile(dir=dist, suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            try:
                with staged.open('rb') as source:
                    shutil.copyfileobj(source, output)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            temporary.replace(result)
        finally:
            temporary.unlink(missing_ok=True)
        print(result)
        print('SHA256:', hashlib.sha256(result.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()

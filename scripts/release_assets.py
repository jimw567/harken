#!/usr/bin/env python3
"""Validate the exact release asset set and stage checksums; no network or uploads."""
import argparse
import hashlib
from pathlib import Path
import re
import stat
import tomllib


def stage(root, version, tag):
    root = Path(root)
    if not re.fullmatch(r'0\.[0-9]+\.[0-9]+', version) or tag != 'v' + version:
        raise ValueError('Tag must match the packaged beta version')
    source_name = 'harken-source.tar.gz'
    final_source = 'harken-' + version + '-source.tar.gz'
    expected = {
        'harken_server-' + version + '-py3-none-any.whl',
        'Harken_' + version + '_x64-setup.exe',
        'Harken_' + version + '_aarch64.app.zip',
        'Harken_' + version + '_x86_64.app.zip',
        source_name,
    }
    if root.is_symlink() or not root.is_dir():
        raise ValueError('A real asset directory is required')
    if {p.name for p in root.iterdir()} != expected:
        raise ValueError('Expected exactly wheel, Windows installer, two Mac apps and source')
    for name in expected:
        info = (root / name).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            raise ValueError('Release assets must be nonempty regular files')
    # Read and hash all inputs before changing the staging directory.
    digests = {}
    for name in sorted(expected):
        digest = hashlib.sha256()
        with (root / name).open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        digests[final_source if name == source_name else name] = digest.hexdigest()
    (root / source_name).rename(root / final_source)
    with (root / 'SHA256SUMS.txt').open('x', encoding='ascii', newline='\n') as stream:
        stream.write(''.join(digests[name] + '  ' + name + '\n' for name in sorted(digests)))
    return sorted(digests)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assets', required=True, type=Path)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--tag', required=True)
    args = parser.parse_args()
    version = tomllib.loads(args.project.read_text(encoding='utf-8'))['project']['version']
    try:
        names = stage(args.assets, version, args.tag)
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + '\n')
    print('Staged checksums for ' + str(len(names)) + ' release assets.')


if __name__ == '__main__':
    main()

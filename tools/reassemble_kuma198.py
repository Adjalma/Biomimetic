"""Reassemble the original trained 198M checkpoint with integrity verification."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

EXPECTED = 'f9d65b593ad27e24ade95e202a089e803623cef97d0dc6a20ff7ace14d901fb6'

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def assemble(parts, target):
    manifest = json.loads((parts / 'manifest.json').read_text())
    if manifest['sha256'] != EXPECTED or manifest['source'] != 'expanded-1023.pt':
        raise ValueError('Wrong checkpoint')
    entries = manifest['parts']
    if [x['name'] for x in entries] != [f'kuma198-{i:02d}.bin' for i in range(len(entries))]:
        raise ValueError('Wrong part order')
    for entry in entries:
        path = parts / entry['name']
        if path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
            raise ValueError(f'Invalid part: {path.name}')
    if target.exists():
        raise FileExistsError(target)
    temp = target.with_suffix('.partial')
    with temp.open('xb') as dest:
        for entry in entries:
            with (parts / entry['name']).open('rb') as src:
                shutil.copyfileobj(src, dest)
    if temp.stat().st_size != manifest['bytes'] or digest(temp) != EXPECTED:
        raise ValueError('Reconstructed checkpoint mismatch')
    temp.chmod(0o400)
    temp.rename(target)
    print(target, EXPECTED)

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('parts', type=Path)
    p.add_argument('target', type=Path)
    a = p.parse_args()
    assemble(a.parts, a.target)

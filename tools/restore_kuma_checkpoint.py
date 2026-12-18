"""Recover the checkpoint identified by the local profile from a file or installer."""

from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


def restore(profile: Path, source: Path) -> Path:
    settings = json.loads(profile.read_bytes())
    target = profile.parent / settings['local_path']
    expected = settings['checkpoint_sha256']
    if target.exists():
        with target.open('rb') as current:
            if file_digest(current, 'sha256').hexdigest() == expected:
                return target
        raise ValueError(f'O destino já contém um arquivo diferente: {target}')

    def copy_verified(incoming):
        digest = sha256()
        with TemporaryDirectory(dir=target.parent, prefix=f'.{target.name}.') as folder:
            temporary = Path(folder) / target.name
            with temporary.open('wb') as output:
                for chunk in iter(lambda: incoming.read(1024 * 1024), b''):
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError('O SHA-256 dos pesos diverge do perfil.')
            # Link only after verification. An existing destination is never replaced.
            target.hardlink_to(temporary)

    if source.suffix.lower() == '.zip':
        with ZipFile(source) as installer:
            members = [member for member in installer.infolist() if member.filename == target.name]
            if len(members) != 1:
                raise ValueError(f'O instalador deve conter uma cópia de {target.name} na raiz.')
            with installer.open(members[0]) as incoming:
                copy_verified(incoming)
    else:
        with source.open('rb') as incoming:
            copy_verified(incoming)
    return target


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('source', type=Path)
    try:
        restored = restore(**vars(parser.parse_args()))
    except (BadZipFile, KeyError, OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    print(f'Checkpoint conferido: {restored}')

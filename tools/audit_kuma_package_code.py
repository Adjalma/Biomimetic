"""Record code and checkpoint identity across the Kuma installer and research ZIP."""

from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
from pathlib import Path
from zipfile import ZipFile


def audit(installer, research):
    with ZipFile(installer) as app, ZipFile(research) as lab:
        profile = json.loads(app.read('perfil-kuma-local.json'))
        evaluation = json.loads(lab.read('perfil-kuma-local.json'))
        if profile != evaluation:
            raise ValueError('Kuma profiles differ between the installer and research archive')
        checkpoint = profile['local_path']
        with app.open(checkpoint) as stream:
            digest = file_digest(stream, 'sha256').hexdigest()
        if digest != profile['checkpoint_sha256']:
            raise ValueError('The checkpoint packaged in the installer differs from both profiles')
        installed = {name for name in app.namelist() if name.endswith('.py')}
        researched = {name for name in lab.namelist() if name.endswith('.py')}
        changed = {}
        for name in sorted(installed & researched):
            installed_bytes, research_bytes = app.read(name), lab.read(name)
            if installed_bytes != research_bytes:
                changed[name] = {'installer_sha256': sha256(installed_bytes).hexdigest(),
                                 'research_sha256': sha256(research_bytes).hexdigest()}
    return {'complete': True, 'promoted': False, 'checkpoint_sha256': digest,
            'profile_matches': True, 'common_modules': len(installed & researched),
            'identical_modules': len(installed & researched) - len(changed),
            'installer_only': sorted(installed - researched), 'changed': changed}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('installer', 'research', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = audit(args.installer, args.research)
    temporary = args.output.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temporary.replace(args.output)
    print(result, flush=True)

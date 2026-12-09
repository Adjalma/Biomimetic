"""Empacota somente o código da continuação; não inclui dados ou pesos."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED


def build(output):
    root=Path(__file__).resolve().parents[1]
    manifest={'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
              'purpose':'continuation-after-completed-base-training','production_ready':False,'files':{}}
    files=[(p,'kuma_native/'+p.name) for p in sorted((root/'kuma_native').glob('*.py'))]+[(root/'LICENSE','LICENSE')]
    with ZipFile(output,'x',compression=ZIP_DEFLATED) as archive:
        for path,name in files:
            raw=path.read_bytes();manifest['files'][name]=sha256(raw).hexdigest();archive.writestr(name,raw)
        archive.writestr('MANIFEST-CYCLE.json',json.dumps(manifest,indent=2))
    print(json.dumps({'path':str(output),'sha256':sha256(output.read_bytes()).hexdigest()}))


if __name__=='__main__':build(Path(sys.argv[1]))

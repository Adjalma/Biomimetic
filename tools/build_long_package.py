"""Pacote fechado de código e dados públicos/fictícios para Kaggle."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED


def build(curriculum, language, output):
    root = Path(__file__).resolve().parents[1]
    files = [(p, 'kuma_native/' + p.name) for p in sorted((root/'kuma_native').glob('*.py'))]
    files += [(curriculum/'training/examples.jsonl', 'curriculum/examples.jsonl')]
    files += [(p, 'curriculum/sources/'+p.name) for p in sorted((curriculum/'training/sources').glob('*.md'))]
    files += [(language/n, 'language/'+n) for n in ('train.bin','validation.bin','sources.jsonl','manifest.json','ATTRIBUTION.md')]
    files += [(root/'LICENSE', 'LICENSE')]
    manifest = {'parameters':99507456, 'pretrained_weights':False, 'reserved_test_included':False,
                'production_ready':False, 'human_reviewed_domain_data':False,
                'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
                'files':{}}
    with ZipFile(output,'x',compression=ZIP_DEFLATED) as z:
        for p,name in files:
            raw=p.read_bytes()
            manifest['files'][name]=sha256(raw).hexdigest()
            z.writestr(name,raw)
        z.writestr('MANIFEST-LONG.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    print(json.dumps({'path':str(output),'bytes':output.stat().st_size,'sha256':sha256(output.read_bytes()).hexdigest()}))


if __name__=='__main__':
    build(*(Path(p) for p in sys.argv[1:]))

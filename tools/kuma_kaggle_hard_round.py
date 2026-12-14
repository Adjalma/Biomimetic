"""Package the second private Kaggle round as a small notebook update."""

import argparse
import json
from pathlib import Path

from tools.package_kuma_unified_kaggle import cell


def build(source, output):
    repo = Path(__file__).resolve().parents[1]
    notebook = json.loads(source.read_bytes())
    experiment = (repo / 'tools/benchmark_kuma_hard_layouts.py').read_text()
    original = ''.join(notebook['cells'][2]['source'])
    setup = original.split('unified = Path', 1)[0]
    setup = setup.replace('from tools.train_kuma_unified import run\n', '')
    setup = setup.replace('from tools.validate_kuma_unified import run as verify_retention\n', '')
    setup += """from tools.benchmark_kuma_hard_layouts import run as challenge
from kuma_native.unified import UnifiedKuma
supplied = list(Path('/kaggle/input').rglob('kuma-unificada-500m-v2.pt'))
if supplied:
    model, = supplied
else:
    model = Path('/tmp/kuma-integra.pt')
    build(profile_path, expanded, assets / 'adapter.pt', assets / 'writer.pt',
          {name: assets / (name + '.pt') for name in ('incorporated', 'conflict')}, model)
check = UnifiedKuma(model)
assert check.metadata['lineage']['kaggle_parent_sha256'] == 'd54bb1fdd57ede80589b8c8a0843ec0496a5038ed209af17aefc8538b00bafca'
del check
challenge(SimpleNamespace(checkpoint=model, previous=root / 'previous', output=out / 'casos-dificeis',
                          device='cuda', scenes=375, threads=2, rounds=4))
"""
    notebook['cells'][0] = cell('# Kuma unificada · formulações difíceis\n'
                                'Compare aprendizado sequencial e Reptile em ETs e PPUs fictícias '
                                'com linguagem documental e avaliação de casos recusados.', prose=True)
    notebook['cells'][2] = cell(f"(root / 'tools/benchmark_kuma_hard_layouts.py').write_text({experiment!r})\n" + setup)
    output.write_text(json.dumps(notebook, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.source, args.output)


if __name__ == '__main__':
    main()

"""Create a self-contained Kaggle notebook with only verified research artifacts."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from tools.build_kuma_unified import DELTAS, KAGGLE_PARENT


def cell(source, *, prose=False):
    if not prose:
        compile(source, 'Kuma unificada no Kaggle', 'exec')
    common = {'cell_type': 'markdown' if prose else 'code', 'metadata': {},
              'source': source.splitlines(keepends=True)}
    return common if prose else {**common, 'execution_count': None, 'outputs': []}


def package(research, output, scenes, reserve, rounds):
    repo = Path(__file__).resolve().parents[1]
    work = research / 'kuma-unificada'
    previous = research / 'overnight-2026-12-13'
    original = work / 'kaggle-source'
    archive = BytesIO()
    with ZipFile(archive, 'w', ZIP_DEFLATED) as bundle:
        for folder in ('kuma_native', 'tools'):
            for source in sorted((repo / folder).glob('*.py')):
                bundle.write(source, source.relative_to(repo))

        def write_artifact(record, name, *, original_bytes=True):
            data = Path(record['path']).read_bytes()
            if sha256(data).hexdigest() != record['sha256']:
                raise ValueError(f'Divergent source artifact: {name}')
            if original_bytes:
                bundle.writestr(str(name), data)
            record['path'] = '/tmp/kuma-unificada/' + str(name)
            return data

        conversation = json.loads((research / 'autonomous-2026-12-12/perfil-conversa-kuma.json').read_bytes())
        for role, record in conversation['artifacts'].items():
            if role == 'parent':
                record['path'] = 'REPLACED_AT_RUNTIME'
            else:
                write_artifact(record, f'artifacts/chat-{role}.pt')
        decision = json.loads(Path(conversation['clause_correction_arguments']['decision']).read_bytes())
        evaluation = {'path': decision['evaluation'], 'sha256': decision['evaluation_sha256']}
        write_artifact(evaluation, 'artifacts/clause-evaluation.json')
        decision['evaluation'] = evaluation['path']
        decision_path = 'artifacts/clause-decision.json'
        bundle.writestr(decision_path, json.dumps(decision, ensure_ascii=False))
        conversation['clause_correction_arguments']['decision'] = '/tmp/kuma-unificada/' + decision_path
        bundle.writestr('artifacts/conversation.json', json.dumps(conversation, ensure_ascii=False))

        quantity = json.loads((previous / 'perfil-quantidades-transferencia-verificado.json').read_bytes())
        write_artifact(quantity['frozen_parent'], 'artifacts/quantity-parent.pt')
        for stage in quantity['stages']:
            write_artifact(stage, f"artifacts/quantity-{stage['name']}.pt")
        for role, path in (('cases', 'cases.json'), ('proof', 'verificacao-execucao.json')):
            write_artifact(quantity[role], f'previous/quantidades-transferencia-nova/{path}')
        bundle.writestr('artifacts/quantities.json', json.dumps(quantity, ensure_ascii=False))

        for name in ('adapter.pt', 'writer.pt', 'protected.json'):
            bundle.write(original / name, f'artifacts/{name}')
        for key, folder, prefix in (('incorporated', 'correcao', 'incorporadas'), ('conflict', 'conflitos', 'conflitos')):
            path = previous / f'kuma-500m-{folder}/kuma-500m-{prefix}-sequential-delta.pt'
            write_artifact({'path': str(path), 'sha256': DELTAS[key]}, f'artifacts/{key}.pt')
        for folder in ('correcao', 'conflitos', 'entrevistas'):
            for name in ('cases.json', 'report.json'):
                relative = f'kuma-500m-{folder}/{name}'
                bundle.write(previous / relative, f'previous/{relative}')
        for relative in ('gps-et-13-secoes/et-aprovada-ficticia.json', 'reproducao-demo-gps.json'):
            bundle.write(previous / relative, f'previous/{relative}')

    raw = archive.getvalue()
    with ZipFile(BytesIO(raw)) as bundle:
        manifest = {name: sha256(bundle.read(name)).hexdigest() for name in bundle.namelist()}
    payload = output.with_name('kuma-unificada-artifacts.zip')
    payload.write_bytes(raw)
    setup = f"""import hashlib, io, json, shutil, sys, zipfile
from pathlib import Path
from types import SimpleNamespace
root = Path('/tmp/kuma-unificada')
inputs = Path('/kaggle/input')
matches = list(inputs.rglob({payload.name!r}))
if len(matches) == 1:
    raw = matches[0].read_bytes()
    assert hashlib.sha256(raw).hexdigest() == {sha256(raw).hexdigest()!r}
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        bundle.extractall(root)
    del raw
else:
    roots = [path.parent.parent for path in inputs.rglob('conversation.json')
             if path.parent.name == 'artifacts' and (path.parent.parent / 'kuma_native').is_dir()]
    assert len(roots) == 1, 'Anexe o dataset privado de artefatos da Kuma unificada.'
    expected = {manifest!r}
    for name, digest in expected.items():
        source = roots[0] / name
        assert hashlib.sha256(source.read_bytes()).hexdigest() == digest, name
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
sys.path.insert(0, str(root))
"""
    run = f"""import torch
from kuma_native.long_training import file_hash
from tools.build_kuma_unified import build
from tools.train_kuma_unified import run
from tools.validate_kuma_unified import run as verify_retention
assert torch.cuda.is_available(), 'Selecione uma GPU na configuração do Kaggle.'
torch.set_num_threads(2)
assets = root / 'artifacts'
profile_path = assets / 'conversation.json'
profile = json.loads(profile_path.read_bytes())
def find_input(filename, digest):
    for candidate in Path('/kaggle/input').rglob(filename):
        if file_hash(candidate) == digest:
            return candidate
    raise FileNotFoundError(f'Anexe a versão histórica com {{filename}} e SHA-256 {{digest}}')
profile['artifacts']['parent']['path'] = str(find_input('expanded-1023.pt', profile['artifacts']['parent']['sha256']))
profile_path.write_text(json.dumps(profile))
expanded = find_input('kuma-500m-inicial.pt', {KAGGLE_PARENT!r})
out = Path('/kaggle/working/kuma-unificada')
out.mkdir(exist_ok=True)
unified = Path('/tmp/kuma-integra.pt')
result = build(profile_path, expanded, assets / 'adapter.pt', assets / 'writer.pt',
               {{name: assets / (name + '.pt') for name in ('incorporated', 'conflict')}}, unified)
print('Checkpoint unificado', result, flush=True)
run(SimpleNamespace(checkpoint=unified, previous=root / 'previous', quantity_profile=assets / 'quantities.json',
                    output=out / 'evolucao', device='cuda', scenes={scenes}, reserve={reserve}, rounds={rounds}))
final = out / 'evolucao/kuma-unificada-500m-v2.pt'
retention = verify_retention(final, root / 'previous', out / 'retencao.json', device='cuda')
assert retention['retention_gate'], 'Retenção regressiva na GPU. Confira as respostas divergentes no relatório.'
"""
    notebook = {
        'nbformat': 4, 'nbformat_minor': 4,
        'metadata': {'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'}},
        'cells': [cell('# Kuma unificada de 500 milhões\n'
                       'Pesquisa com ETs e PPUs fictícias, replay, Reptile e avaliação reservada. '
                       'Entradas verificadas por SHA-256 e saídas privadas do experimento.', prose=True),
                  cell(setup), cell(run)],
    }
    output.write_text(json.dumps(notebook, ensure_ascii=False))
    print(output, output.stat().st_size, payload, payload.stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('research', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--scenes', type=int, default=300)
    parser.add_argument('--reserve', type=int, default=32)
    parser.add_argument('--rounds', type=int, default=4)
    args = parser.parse_args()
    package(args.research, args.output, args.scenes, args.reserve, args.rounds)


if __name__ == '__main__':
    main()

"""Package a private, offline-capable Kuma research notebook."""
import argparse
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


COMMON = ('__init__', 'benchmark_growth_meta', 'train_procedure_decoder_meta',
          'train_procedure_staircase', 'train_grounded_contract_reply', 'train_natural_contract_qa',
          'train_conditioned_procedures')
EXPERIMENTS = ('train_conditioned_procedures', 'train_procedure_memory', 'train_evidence_footing',
               'train_procedure_opening', 'train_technical_draft', 'train_quantity_language_diversity',
               'benchmark_evidence_transfer', 'benchmark_anchored_retention')
ARCHIVED_EVIDENCE = ('benchmark_evidence_transfer', 'benchmark_anchored_retention')


def package(repo, adapter, target, experiment, device, size, rounds, queries, expert=None, epochs=3,
            specialization='section', isolate_citations=False):
    content = BytesIO()
    modules = set((*COMMON, experiment))
    if experiment == 'train_procedure_opening':
        modules.add('benchmark_procedure_expert')
    if experiment in ARCHIVED_EVIDENCE:
        modules.add('train_evidence_footing')
    with ZipFile(content, 'w', ZIP_DEFLATED, compresslevel=8) as archive:
        for path in sorted((repo/'kuma_native').glob('*.py')):
            archive.write(path, path.relative_to(repo).as_posix())
        for name in sorted(modules):
            path = repo/'tools'/f'{name}.py'
            archive.write(path, path.relative_to(repo).as_posix())
        archive.write(adapter, 'reference-adapter.pt')
        if expert is not None:
            archive.write(expert, 'reference-expert.pt')
    raw = content.getvalue()
    encoded = b64encode(raw).decode()
    parts = '\n'.join('    ' + repr(encoded[i:i+4096]) for i in range(0, len(encoded), 4096))
    setup = """import base64, hashlib, io, sys, zipfile
from pathlib import Path
root = Path('/tmp/kuma-procedure-src')
payload = base64.b64decode(
""" + parts + f"""
)
assert hashlib.sha256(payload).hexdigest() == {sha256(raw).hexdigest()!r}
with zipfile.ZipFile(io.BytesIO(payload)) as package:
    assert all(not Path(name).is_absolute() and '..' not in Path(name).parts for name in package.namelist())
    package.extractall(root)
sys.path.insert(0,str(root))
"""
    destination = "Path('/kaggle/working/kuma-procedure-experiment')"
    additional_setup = ''
    if experiment in ARCHIVED_EVIDENCE:
        additional_setup = """evidence = [p.parent for p in Path('/kaggle/input').rglob('report.json')
            if (p.parent/'sequential_uniform.pt').is_file() and (p.parent/'reptile_uniform.pt').is_file()]
assert len(evidence)==1, 'Anexe a saída KUMA_198M_Respostas_Ancoradas_CPU.'
"""
        settings = 'batch_size=4' if experiment == 'benchmark_evidence_transfer' else "checkpoint_name='reptile_weighted'"
        if experiment == 'benchmark_anchored_retention' and isolate_citations:
            settings += ', isolated=True'
        invocation = f"run(matches[0], root/'reference-adapter.pt', evidence[0], {destination}, scenes={size}, {settings})"
    else:
        arguments = f'device={device!r}'
        if experiment == 'train_quantity_language_diversity':
            arguments += f', scenes={size}, epochs={epochs}'
        else:
            arguments += f', rounds={rounds}'
            if experiment == 'train_procedure_memory':
                arguments += f', size={size}, queries={queries}'
            else:
                arguments += f', scenes={size}'
        if expert is not None:
            arguments += ", expert_file=root/'reference-expert.pt'"
        if experiment == 'train_technical_draft':
            arguments += f', specialization={specialization!r}'
        invocation = f"run(matches[0], root/'reference-adapter.pt', {destination}, {arguments})"
    code = f"""import torch
from kuma_native.long_training import file_hash
from tools.train_natural_contract_qa import ACTIVE_198M_SHA
from tools.{experiment} import run
torch.set_num_threads({4 if device == 'cpu' else 2})
if {device!r} == 'cuda':
    assert torch.cuda.is_available(), 'Selecione uma GPU.'
matches = [p for p in Path('/kaggle/input').rglob('expanded-1023.pt') if file_hash(p)==ACTIVE_198M_SHA]
assert len(matches)==1, 'Anexe a saída KUMA_Etapa1_Treino_198M.'
{additional_setup}{invocation}
"""
    def code_cell(source):
        compile(source, 'kuma_notebook', 'exec')
        return {'cell_type':'code', 'metadata':{}, 'execution_count':None, 'outputs':[],
                'source': source.splitlines(keepends=True)}
    notebook = {'nbformat':4, 'nbformat_minor':4, 'metadata':{'kernelspec':
                {'display_name':'Python 3','language':'python','name':'python3'}},
                'cells':[{'cell_type':'markdown','metadata':{},'source':[
                    '# Kuma · ensaio de evolução e meta-learning\n',
                    'Pesquisa de arquitetura com dados fictícios e checkpoint original preservado.']},
                    code_cell(setup),code_cell(code)]}
    target.write_text(json.dumps(notebook,ensure_ascii=False),encoding='utf-8')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('adapter', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--experiment',choices=EXPERIMENTS,required=True)
    parser.add_argument('--device',choices=('cuda','cpu'),default='cuda')
    parser.add_argument('--size',type=int,default=6)
    parser.add_argument('--rounds',type=int,default=90)
    parser.add_argument('--queries',type=int,default=2)
    parser.add_argument('--epochs',type=int,default=3)
    parser.add_argument('--specialization',choices=('section','evidence_state'),default='section')
    parser.add_argument('--isolate-citations',action='store_true')
    parser.add_argument('--expert',type=Path)
    args=parser.parse_args()
    if min(args.size,args.rounds,args.queries,args.epochs)<1:
        parser.error('Positive budgets required')
    if args.expert is not None and args.experiment != 'train_procedure_opening':
        parser.error('--expert is supported only for train_procedure_opening')
    if args.experiment in ARCHIVED_EVIDENCE and args.device != 'cpu':
        parser.error('The archived evidence comparisons use CPU')
    if args.isolate_citations and args.experiment != 'benchmark_anchored_retention':
        parser.error('--isolate-citations applies only to the anchored retention experiment')
    package(Path(__file__).resolve().parents[1],args.adapter,args.output,args.experiment,args.device,
            args.size,args.rounds,args.queries,args.expert,args.epochs,args.specialization,args.isolate_citations)

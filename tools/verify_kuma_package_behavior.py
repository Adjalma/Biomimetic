"""Compare the same GPS questions using the installer and research code."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RUNNER = '''
import json
from pathlib import Path
import sys
import torch
from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma

torch.set_num_threads(2)
profile = Path('perfil-kuma-local.json')
settings = json.loads(profile.read_bytes())
runtime = UnifiedKuma.from_profile(profile, settings)
chat = runtime.open_chat(evidence_parts=({}, {}, []))
chat.intent_resolver = explicit_gps_contract_route
requests = json.loads(sys.stdin.read())
results = {}
for key, row in requests.items():
    doc = row['document']
    previous = results.get(row.get('followup'), {})
    pilot = GpsPilot(chat, lambda _: (doc, 'et-ficticia.json'))
    results[key] = pilot.answer(doc['id'], doc['updated_at'], row['question'],
                                followup=previous.get('followup'), expected_document_sha256=gps_document_sha256(doc))
print(json.dumps(results, ensure_ascii=False))
'''


def execute(archive_path, active, requests, entry):
    with TemporaryDirectory(prefix=f'kuma-{entry}-behavior-') as folder, ZipFile(archive_path) as archive:
        root = Path(folder)
        profile = json.loads(archive.read('perfil-kuma-local.json'))
        if profile['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError(f'Unexpected active model in {archive_path.name}')
        for name in archive.namelist():
            if name.startswith(('kuma_native/', 'tools/')) and name.endswith('.py') or name == 'perfil-kuma-local.json':
                archive.extract(name, root)
        (root / profile['local_path']).symlink_to(Path(active['local_path']))
        process = subprocess.run([sys.executable, '-c', RUNNER], input=json.dumps(requests, ensure_ascii=False),
                                 cwd=root, text=True, capture_output=True, timeout=180, check=True)
        return json.loads(process.stdout)


def run(profile, installer, research, output):
    active = read(profile)
    with ZipFile(research) as archive:
        document = json.loads(archive.read('avaliacao-retencao/gps-et-13-secoes/et-aprovada-ficticia.json'))
    document['content']['sections'][2]['content'] = 'Norma local fictícia XR-90, revisão 4.'
    document['content']['sections'].append({'number': '3.4', 'status': 'complete',
                                           'content': 'Norma local fictícia XR-90, revisão 8.'})
    requests = {'scope': {'document': document, 'question': 'Qual é o objeto da ET?'},
                'duration': {'document': document, 'question': 'Qual é o prazo de execução da ET?'},
                'actual': {'document': document, 'question': 'O serviço terminou?'},
                'reference_conflict': {'document': document, 'question': 'Qual revisão da norma XR-90 está indicada na ET?'},
                'reference_followup': {'document': document, 'question': '3.4', 'followup': 'reference_conflict'},
                'explicit_reference': {'document': document, 'question': 'Qual revisão da norma XR-90 está indicada na seção 3.4?'}}
    versions = {'installer': execute(installer, active, requests, 'installer'),
                'research': execute(research, active, requests, 'research')}
    checks = {}
    for name, results in versions.items():
        checks[name] = {'object_cited': set(results['scope'].get('evidence', {})) == {'2'},
                        'duration_cited': set(results['duration'].get('evidence', {})) == {'D'},
                        'execution_record_requested': results['actual'].get('reason') == 'execution_evidence_required',
                        'reference_conflict_identified': results['reference_conflict'].get('reason') == 'gps_et_reference_revision_ambiguous',
                        'reference_followup_cited': results['reference_followup'].get('evidence', {}).get('3.4', {}).get('quote')
                        == 'Norma local fictícia XR-90, revisão 8.',
                        'explicit_reference_cited': results['explicit_reference'].get('evidence', {}).get('3.4', {}).get('quote')
                        == 'Norma local fictícia XR-90, revisão 8.'}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'installer_sha256': file_hash(installer),
                          'same_weights': True, 'requests': requests, 'results': versions, 'checks': checks})
    print(checks, flush=True)
    for name, results in versions.items():
        print(name, {key: (row['status'], row.get('reason'), row['answer']) for key, row in results.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'installer', 'research', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

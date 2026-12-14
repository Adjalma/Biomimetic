"""Check a verified clause-routing candidate through the normal local answer pipeline."""
import argparse
import json
from pathlib import Path
import re

import torch

from kuma_native.long_training import file_hash
from tools.benchmark_clause_safeguards import FRESH
from tools.benchmark_contract_chat_references import CASES, amount
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_contract_chat import open_chat
from tools.train_procedure_staircase import write_report


PAYMENT_PROBES = (
    ('jfrj-maintenance/7.4.1/0', 'Quanto tempo o órgão tem para a quitação da medição depois do ateste final?'),
    ('jfrj-maintenance/7.4.1/1', 'Qual prazo de pagamento após o termo definitivo de cada medição?'),
    ('jfrj-maintenance/7.3.3/0', 'Quanto tempo o fiscal tem para dar o aceite definitivo após o recebimento provisório?'),
)


def source_outcome(expected, response):
    if expected is None:
        return 'verified' if response['status'] != 'answered' else 'unsupported'
    if response['status'] != 'answered':
        return 'review'
    source, page, clause = re.fullmatch(r'(.+)#pagina-(\d+)-clausula-([\d.]+)', expected).groups()
    evidence = list(response.get('evidence', {}).values())
    if len(evidence) == 1 and (evidence[0]['source'], evidence[0]['page'], evidence[0]['ref']) == (source, int(page), clause):
        return 'verified'
    return 'unsupported'


def case_name(key):
    if key.startswith('fresh/'):
        _, index = key.split('/')
        key = FRESH[int(index)][0]
    elif key.startswith('payment_probe/'):
        key = PAYMENT_PROBES[int(key.split('/')[1])][0]
    return 'ufsm-equipment' if key.startswith('absent/') else key.split('/')[0]


def run(args):
    profile = json.loads(args.profile.read_text())
    selected = json.loads(args.evaluation.read_text())
    paths = {name: args.root/row['path'] for name, row in profile['artifacts'].items()}
    for role, path in paths.items():
        if file_hash(path) != profile['artifacts'][role]['sha256']:
            raise ValueError(f'Unexpected change in {role}')
    chat = open_chat('', paths['parent'], paths['selector'], paths['generator'], encoder_checkpoint=paths['encoder'],
                     location_generator_checkpoint=paths['location_generator'], clause_router_checkpoint=paths['clause_router'],
                     clause_generator_checkpoint=paths['clause_generator'], clause_correction_checkpoint=args.candidate,
                     clause_decision=args.decision, evidence_parts=({}, {}, []), retry_generation=True)
    correction = chat.clause_correction
    results = {'scope': 'Normal local generation on verified PNCP clauses.',
               'selected_candidate_sha256': file_hash(args.candidate), 'reserved': {}, 'item_retention': {}}
    parts = {name: case_parts(args.public, name) for name in ('ufsm-equipment', 'ufsm-laundry', 'jfrj-maintenance')}
    rows = list(selected['reserved'].items())
    rows.extend((f'payment_probe/{index}', {'question': question, 'expected': selected['reserved'][source]['expected'],
                                          'partition': 'payment_probe'})
                for index, (source, question) in enumerate(PAYMENT_PROBES))
    for key, row in rows:
        chat.parts = parts[case_name(key)]
        outputs = {'expected': row['expected'], 'question': row['question'], 'partition': row['partition']}
        for label, optional in (('baseline', None), ('candidate', correction)):
            chat.last_item = None
            chat.clause_correction = optional
            answer = chat.answer(row['question'])
            outputs[label] = {'outcome': source_outcome(row['expected'], answer), 'response': answer}
        results['reserved'][key] = outputs
        print('CLAUSE CHAT', key, outputs['baseline']['outcome'], outputs['candidate']['outcome'], flush=True)
        write_report(args.output, results)
    from kuma_native.public_procurement import load_public_case

    manifest = json.loads((args.public/'manifest.json').read_text())
    for name, ids in CASES.items():
        official = manifest[name]['sources']
        chat.parts = load_public_case(args.public, name, official, clause_documents=[])
        source = json.loads((args.public/f'{name}-items.json').read_text())
        facts = {row['numeroItem']: row for row in source}
        rows = []
        for item in ids:
            question = f'Quantas unidades estão previstas para o item {item}?'
            outputs = {}
            for label, optional in (('baseline', None), ('candidate', correction)):
                chat.last_item = None
                chat.clause_correction = optional
                outputs[label] = chat.answer(question)
            value = outputs['candidate'].get('evidence', {}).get('quantity', {})
            rows.append({'question': question, 'identical': outputs['baseline'] == outputs['candidate'],
                         'quantity_exact': value.get('text') == amount(facts[item]), **outputs})
        results['item_retention'][name] = rows
        write_report(args.output, results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'profile', 'public', 'evaluation', 'candidate', 'decision', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    run(args)

"""Evaluate item identity and follow-up retention through the public contract chat."""
import argparse
from decimal import Decimal
import json
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.public_procurement import load_public_case
from tools.kuma_contract_chat import open_chat
from tools.train_procedure_staircase import write_report


CASES = {
    'ufsm-equipment': (7, 8),
    'official-materials': (14, 15),
    'official-medications': (2, 3),
    'official-fuel': (4, 5),
}


def questions(first, second):
    return (
        ('canonical', f'Quantas unidades estão previstas para o item {first}?', first, None),
        ('plural', f'E quantas unidades aparecem nos itens {first} e {second}?', None, 'ambiguous_item'),
        ('qualified', f'Qual a quantidade e a unidade do item nº {second}?', second, None),
        ('follow_up', 'E qual o quantitativo desse mesmo item?', second, None),
        ('subitem', f'Qual a quantidade do item {first}.1?', None, 'item_not_found'),
        ('reset_after_absent', 'E a quantidade desse item?', None, 'which_item'),
        ('canonical', f'Quantas unidades estão previstas para o item {second}?', second, None),
        ('range', f'Quantas unidades aparecem para os itens {first} a {second}?', None, 'ambiguous_item'),
        ('padded', f'Quantas unidades são do item {first:02d}?', first, None),
        ('multiple_qualified', f'Quantas unidades são do item {second}, do item nº {first}?', None, 'ambiguous_item'),
        ('following_unanchored', 'E a quantidade desse item?', None, 'which_item'),
    )


def amount(record):
    return format(Decimal(str(record['quantidade'])).normalize(), 'f').replace('.', ',')


def score(chat_result, original, expected, reason, url):
    if reason:
        return chat_result['status'] == 'review' and chat_result.get('reason') == reason
    qty = chat_result.get('evidence', {}).get('quantity', {})
    return (chat_result['status'] == 'answered' and chat_result.get('route') == 'IQ'
            and qty.get('source') == url and qty.get('ref') == f'Item {expected} / quantidade'
            and qty.get('text') == amount(original[expected]))


def run(public, profile, output):
    definitions = json.loads((public/'manifest.json').read_text())
    selected = json.loads(profile.read_text())
    root = public.parent
    paths = {role: root/info['path'] for role, info in selected['artifacts'].items()}
    for role, path in paths.items():
        if file_hash(path) != selected['artifacts'][role]['sha256']:
            raise ValueError(f'Modified chat artifact {role}')
    chat = open_chat('', paths['parent'], paths['selector'], paths['generator'], encoder_checkpoint=paths['encoder'],
                     location_generator_checkpoint=paths['location_generator'], clause_router_checkpoint=paths['clause_router'],
                     clause_generator_checkpoint=paths['clause_generator'], retry_generation=True, evidence_parts=({}, {}, []))
    report = {'profile_sha256': file_hash(profile), 'scope': 'Public PNCP items, with new wording and explicit ID references.',
              'cases': {}}
    for name, (first, second) in CASES.items():
        meta = definitions[name]
        for filename, expected_hash in meta['files_sha256'].items():
            if filename.endswith('.json') or filename.endswith('.txt'):
                if file_hash(public/filename) != expected_hash:
                    raise ValueError(f'Public fixture changed {filename}')
        chat.parts = load_public_case(public, name, meta['sources'], clause_documents=[])
        chat.last_item = None
        raw = json.loads((public/f'{name}-items.json').read_text())
        items = {row['numeroItem']: row for row in raw}
        if first not in items or second not in items:
            raise ValueError(f'Invalid selected public item for {name}')
        rows = []
        for label, question, expected_item, reason in questions(first, second):
            response = chat.answer(question)
            rows.append({'kind': label, 'question': question, 'expected_item': expected_item,
                         'expected_reason': reason, 'correct': score(response, items, expected_item, reason,
                                                                      meta['sources']['items']), **response})
        report['cases'][name] = rows
        print('CHAT REFERENCES', name, sum(row['correct'] is True for row in rows), len(rows), flush=True)
        write_report(output, report)
    rows = [r for result in report['cases'].values() for r in result]
    report['total'] = len(rows)
    report['correct'] = sum(row['correct'] for row in rows)
    report['answered_when_review_was_expected'] = sum(bool(row['expected_reason']) and row['status']=='answered' for row in rows)
    write_report(output, report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('public', 'profile', 'output'):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    run(args.public, args.profile, args.output)

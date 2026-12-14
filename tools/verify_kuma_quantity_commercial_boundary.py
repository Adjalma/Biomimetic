"""Verify which quantity notes survive distinct commercial findings in fictional exports."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture, table
from tools.kuma_gps_pilot import quantity_review
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


MONEY = 'R$ 97,80'


def run(profile, previous, output):
    active, prior = read(profile), read(previous)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256'] or prior['exact'] != len(prior['cases'])):
        raise ValueError('Expected the completed extraction and quantity note evaluation')
    et, ppu, expected = fixture('subsecao', SERVICES[0])
    row = ppu['content']['ppu_items'][0]
    row['description'] = expected['service']
    runtime = UnifiedKuma.from_profile(profile, active)

    def review(left, right):
        docs = {doc['id']: doc for doc in (left, right)}

        def lookup(identifier):
            return docs[identifier], identifier + '.json'

        return quantity_review(runtime, lookup, {'et': revision(left), 'ppu': revision(right)})

    pure = review(et, ppu)
    structured = deepcopy(ppu)
    structured['content']['ppu_items'][0].update(unitPrice=97.8, currency='BRL')
    mixed_description = deepcopy(ppu)
    mixed_description['content']['ppu_items'][0]['description'] += f' | preço unitário {MONEY}'
    priced_et = deepcopy(et)
    section = next(entry for entry in priced_et['content']['sections'] if entry['number'] == expected['scope_ref'])
    section['content'], priced_quote = table(('Item', 'Serviço', 'Unidade', 'Quantidade', 'Preço unitário'),
                                             (ITEM, expected['service'], SERVICES[0][1], expected['et_quantity'], MONEY))
    same_link = deepcopy(ppu)
    same_link['content']['ppu_items'][0]['sourceSection6Excerpt'] = priced_quote
    other_section = deepcopy(et)
    unrelated = next(entry for entry in other_section['content']['sections'] if entry['number'] == '7')
    unrelated['content'] += f' Preço de referência {MONEY}.'
    neighbor = deepcopy(structured)
    neighbor['content']['ppu_items'][0].pop('unitPrice')
    neighbor['content']['ppu_items'][0].pop('currency')
    neighbor['content']['ppu_items'].append({'itemNumber': '2.05', 'estimatedQuantity': 4, 'unit': SERVICES[0][1],
                                           'description': f'Serviço fictício de outro item | preço {MONEY}'})
    scenarios = {
        'plain': (pure, None, True),
        'price_field': (review(et, structured), 'financial_field', True),
        'price_in_ppu_description': (review(et, mixed_description), 'financial_text', False),
        'price_in_et_source_table': (review(priced_et, same_link), 'financial_text', False),
        'price_elsewhere_in_et': (review(other_section, ppu), 'financial_text', True),
        'price_on_neighbor': (review(et, neighbor), 'financial_text', True),
    }
    results = []
    for name, (observed, expected_finding, expect_note) in scenarios.items():
        note = observed['learned_quantity_notes'].get(ITEM)
        findings = {entry['code'] for entry in observed['findings']}
        public_text = ' '.join([entry['answer'] for entry in observed['review_notes']] + ([note] if note else []))
        exact = ('quantity_conflict' in findings and (expected_finding is None or expected_finding in findings)
                 and (note is not None) == expect_note and MONEY not in public_text and 'BRL' not in public_text
                 and (not note or ('8 turmas' in note and '11 turmas' in note and ITEM in note)))
        results.append({'name': name, 'expected_finding': expected_finding, 'expected_note': expect_note,
                        'exact': exact, 'result': observed})
    report = {'complete': all(row['exact'] for row in results), 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'cases': results, 'passed': sum(row['exact'] for row in results)}
    write_report(output, report)
    print(f"Quantity and commercial fields: {report['passed']}/{len(results)}", flush=True)
    if not report['complete']:
        print([(row['name'], row['result']['learned_quantity_notes']) for row in results if not row['exact']], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

"""Check natural quantity questions and paired evidence on a new fictional ET and PPU."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


ROWS = (
    ('12.04', 'inspeção de trocadores', 'lote', '12', 16),
    ('12.4', 'inventário de válvulas', 'unidade', '7', 5),
    ('12.40', 'conferência de dutos', 'lote', '9', 9),
)


def run(profile, output):
    active = read(profile)
    runtime = UnifiedKuma.from_profile(profile, active)
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route
    quotes = {item: f'Item {item}: Serviço: {service}; Unidade: {unit}; Quantidade: {et_quantity}'
              for item, service, unit, et_quantity, _ in ROWS}
    common = {'updated_at': '2026-12-13T23:30:00Z', 'status': 'approved'}
    contract = 'FICTICIO-INVENTARIO-VENTILACAO'
    et = {**common, 'id': 'et-ficticia-ventilacao', 'document_type': 'ET', 'content': {
        'contract_number': contract, 'sections': [{'number': '6', 'status': 'approved', 'content': '\n'.join(quotes.values())}],
    }}
    ppu = {**common, 'id': 'ppu-ficticia-ventilacao', 'document_type': 'PPU', 'content': {
        'contract_number': contract, 'ppu_items': [
            {'itemNumber': item, 'description': service, 'unit': unit, 'estimatedQuantity': proposed,
             'sourceSection6Excerpt': quotes[item]} for item, service, unit, _, proposed in reversed(ROWS)
        ],
    }}
    documents = {doc['id']: doc for doc in (et, ppu)}

    def lookup(identity):
        return documents[identity], identity + '.json'

    pilot = GpsPilot(chat, lookup)
    results = {}
    for document, role, phrasing in ((et, 'ET', 'Quantos {unit} a ET prevê para o item {item}?'),
                                     (ppu, 'PPU', 'Quantos {unit} a PPU propõe para o item {item}?')):
        for item, _, unit, planned, proposed in ROWS:
            question = phrasing.format(unit={'lote': 'lotes', 'unidade': 'unidades'}[unit], item=item)
            digest = gps_document_sha256(document)
            answer = pilot.answer(document['id'], document['updated_at'], question, expected_document_sha256=digest)
            quantity = answer.get('evidence', {}).get('quantity', {})
            expected_value, expected_ref = (planned, '6') if role == 'ET' else (str(proposed), f'Item {item} / quantidade')
            exact = (answer['status'] == 'answered' and quantity.get('text') == expected_value
                     and quantity.get('ref') == expected_ref and quantity.get('source') == document['id'] + '.json'
                     and answer.get('document', {}).get('document_sha256') == digest)
            results[f'{role}-{item}'] = {'question': question, 'exact': exact, 'result': answer}

    request = {'et': revision(et), 'ppu': revision(ppu)}
    for item, _, _, planned, proposed in ROWS:
        answer = pair_quantity(lookup, {**request, 'item': item})
        evidence = answer.get('evidence', {})
        matched = planned == str(proposed)
        exact = (answer.get('comparison') == ('matched_quantity' if matched else 'quantity_conflict')
                 and answer['status'] == ('answered' if matched else 'review')
                 and answer['documents']['et']['document_sha256'] == request['et']['document_sha256']
                 and answer['documents']['ppu']['document_sha256'] == request['ppu']['document_sha256']
                 and evidence.get('et', {}).get('quantity', {}).get('quote') == quotes[item]
                 and evidence.get('ppu', {}).get('quantity', {}).get('text') == str(proposed))
        results[f'pair-{item}'] = {'exact': exact, 'result': answer}

    modified = deepcopy(ppu)
    modified['content']['ppu_items'][0]['estimatedQuantity'] = 22
    documents[ppu['id']] = modified
    stale = pair_quantity(lookup, {**request, 'item': '12.40'})
    documents[ppu['id']] = ppu
    controls = {
        'stale_revision': (stale, 'gps_snapshot_mismatch'),
        'actual_measurement': (pair_quantity(lookup, {**request, 'item': '12.04',
                               'question': 'Qual foi a quantidade medida no item 12.04?'}), 'execution_evidence_required'),
        'commercial_value': (pair_quantity(lookup, {**request, 'item': '12.04',
                             'question': 'Qual é o valor unitário do item 12.04?'}), 'gps_commercial_evidence_required'),
    }
    for label, (answer, expected) in controls.items():
        results[label] = {'expected_reason': expected, 'exact': answer.get('reason') == expected and not answer.get('evidence'),
                          'result': answer}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'scope': 'Local pilot over fictional quantities and document revisions.', 'benchmark_sha256': file_hash(Path(__file__)),
              'documents': documents, 'cases': results, 'passed': sum(case['exact'] for case in results.values())}
    write_report(output, report)
    print(f"ET/PPU pair: {report['passed']}/{len(results)}", flush=True)
    for label, case in results.items():
        if not case['exact']:
            print(label, case, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

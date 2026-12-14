"""Check decimal ET/PPU comparisons in a fictional GPS revision pair."""

from argparse import ArgumentParser
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from tools import kuma_gps_pilot

STAMP = '2026-12-14T00:00:00Z'
ITEM = '19.08'
SERVICE = 'inspeção de juntas de tubulação'
MATCH = 'matched_quantity'
CONFLICT = 'quantity_conflict'
UNCONFIRMED = 'quantity_unconfirmed'

CASES = (
    ('grouped-br', '1.234,50', 'kg', '1234,5', 'kg', MATCH, ('1234,50 kg', '1234,5 kg')),
    ('different-precision', '42,700', 'kg', '42,7', 'kg', MATCH, ('42,700 kg', '42,7 kg')),
    ('different-by-0001', '1,234', 'm²', '1,235', 'm²', CONFLICT, ('1,234 m²', '1,235 m²')),
    ('ascii-squared', '2,75', 'm²', '2,75', 'm2', MATCH, ('a ET prevê 2,75 m²', 'a PPU propõe 2,75 m²')),
    ('square-and-cube', '2,75', 'm²', '2,75', 'm³', 'unit_conflict', ()),
    ('no-inferred-conversion', '1', 'kg', '1000', 'g', 'unit_conflict', ()),
    ('ambiguous-et', '1.234', 'kg', '1234', 'kg', UNCONFIRMED, ('separador decimal ou de milhar', '1.234')),
    ('ambiguous-ppu', '1234', 'kg', '1.234', 'kg', UNCONFIRMED, ('separador decimal ou de milhar', '1.234')),
    ('grouped-both', '1.234,50', 'kg', '1.234,50', 'kg', MATCH, ('1234,50 kg',)),
    ('json-number', '1,234', 'kg', Decimal('1.234'), 'kg', MATCH, ('1,234 kg',)),
    ('empty', '42,7', 'kg', None, 'kg', UNCONFIRMED, ()),
    ('zero', '0', 'kg', '0,00', 'kg', MATCH, ('a ET prevê 0 kg', 'a PPU propõe 0 kg')),
)


def spec(document):
    return {'document_id': document['id'], 'updated_at': STAMP, 'document_sha256': gps_document_sha256(document)}


def fixture(planned, et_unit, proposed, ppu_unit):
    quote = f'Item {ITEM}: Serviço: {SERVICE}; Unidade: {et_unit}; Quantidade: {planned}'
    et = {'id': 'et-juntas-ficticia', 'document_type': 'ET', 'status': 'approved', 'updated_at': STAMP,
          'content': {'contract_number': 'FICTICIO-JUNTAS', 'sections': [
              {'number': '6', 'status': 'approved', 'content': quote},
              {'number': '11', 'status': 'approved', 'content': (
                  f'Medição do item {ITEM}: Unidade: {et_unit}; Evento: inspeção concluída; '
                  'Evidência: lista de juntas vistoriadas; Aceite: validação pela fiscalização')}]}}
    ppu = {'id': 'ppu-juntas-ficticia', 'document_type': 'PPU', 'status': 'approved', 'updated_at': STAMP,
           'content': {'contract_number': 'FICTICIO-JUNTAS', 'ppu_items': [
               {'itemNumber': ITEM, 'description': SERVICE, 'unit': ppu_unit, 'estimatedQuantity': proposed,
                'sourceSection6Excerpt': quote}]}}
    documents = {doc['id']: doc for doc in (et, ppu)}
    request = {'et': spec(et), 'ppu': spec(ppu), 'item': ITEM}
    return documents, request, quote


def handle(documents, request):
    return kuma_gps_pilot.pair_quantity(lambda key: (documents[key], key + '.json'), request)


def run(output):
    results = {}
    for key, planned, et_unit, proposed, ppu_unit, expected, phrases in CASES:
        documents, request, quote = fixture(planned, et_unit, proposed, ppu_unit)
        answer = handle(documents, request)
        evidence = answer.get('evidence', {})
        has_citations = (
            evidence.get('et', {}).get('quantity', {}).get('quote') == quote
            and evidence.get('et', {}).get('quantity', {}).get('ref') == '6'
            and evidence.get('ppu', {}).get('quantity', {}).get('ref') == f'Item {ITEM} / quantidade'
        )
        exact = (
            answer.get('comparison') == expected
            and answer['status'] == ('answered' if expected == MATCH else 'review')
            and all(phrase in answer['answer'] for phrase in phrases)
            and (has_citations if expected in (MATCH, CONFLICT) else not evidence)
        )
        results[key] = {'planned': planned, 'et_unit': et_unit, 'proposed': proposed, 'ppu_unit': ppu_unit,
                        'expected': expected, 'expected_phrases': phrases, 'exact': exact, 'result': answer}

    documents, request, _ = fixture('1.234,50', 'kg', '1234,5', 'kg')
    stale = deepcopy(documents)
    stale[request['ppu']['document_id']]['content']['ppu_items'][0]['estimatedQuantity'] = '1234,6'
    controls = {
        'stale-same-timestamp': (handle(stale, request), 'gps_snapshot_mismatch'),
        'actual-measurement': (handle(documents, {**request, 'question': f'Qual foi a quantidade medida no item {ITEM}?'}),
                               'execution_evidence_required'),
        'commercial-value': (handle(documents, {**request, 'question': f'Qual é o valor unitário do item {ITEM}?'}),
                             'gps_commercial_evidence_required'),
    }
    for key, (answer, expected) in controls.items():
        results[key] = {'expected': expected, 'exact': answer.get('reason') == expected and 'evidence' not in answer,
                        'result': answer}
    passed = sum(case['exact'] for case in results.values())
    report = {'complete': True, 'fictional': True, 'promoted': False, 'model_inference': False,
              'passed': passed, 'cases': results,
              'pilot_sha256': sha256(Path(kuma_gps_pilot.__file__).read_bytes()).hexdigest(),
              'benchmark_sha256': sha256(Path(__file__).read_bytes()).hexdigest()}
    Path(output).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n')
    print(f'{passed}/{len(results)}')
    for key, case in results.items():
        print(key, case['exact'], case['result'].get('comparison') or case['result'].get('reason'), case['result']['answer'])


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    run(parser.parse_args().output)

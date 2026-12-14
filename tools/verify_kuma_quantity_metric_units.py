"""Check explicit units and exact sums in the local GPS chat with fictional ETs."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma
from tools.verify_kuma_decimal_et_ppu import fixture


CONVERSION = 'gps_quantity_unit_conversion_required'
SUM = 'Qual o total previsto na ET somando as quantidades dos itens {items}?'
CASES = {
    'grouped_sum': ('1.234,50', 'kg', '0,05', 'kg', SUM.format(items='19.08 e 19.09'), None, '1234,55 kg'),
    'decimal_sum': ('1,123', 'm²', '0,007', 'm2', SUM.format(items='19.08 e 19.09'), None, '1,130 m²'),
    'ambiguous_sum': ('1.234', 'kg', '0,05', 'kg', SUM.format(items='19.08 e 19.09'), 'some_items_require_review', None),
    'mixed_sum': ('1,5', 'kg', '500', 'g', SUM.format(items='19.08 e 19.09'), 'gps_quantity_sum_unit_mismatch', None),
    'overlapping_sum': ('1,5', 'kg', '0,5', 'kg', SUM.format(items='19.08 e 19.08.1'), 'gps_quantity_sum_overlapping_items', None),
    'tonnes': ('1.234,50', 'kg', '0,05', 'kg', 'Qual é a quantidade prevista em toneladas do item 19.08 na ET?', CONVERSION, None),
    'grams': ('1,5', 'kg', '500', 'g', 'Quantos gramas a ET prevê para o item 19.08?', CONVERSION, None),
    'kg': ('1,5', 'kg', '500', 'g', 'Quantos kg a ET prevê para o item 19.08?', None, None),
    'litres': ('1,5', 'm³', '500', 'L', 'Quantos litros a ET prevê para o item 19.08?', CONVERSION, None),
    'square_metres': ('1,5', 'm²', '500', 'cm²', 'Qual é a quantidade em m² do item 19.08 na ET?', None, None),
    'pounds': ('1,5', 'kg', '500', 'g', 'Qual é a quantidade prevista em libras do item 19.08 na ET?', CONVERSION, None),
}
RESERVE = {
    'millimetres': ('2,75', 'm', '50', 'cm', 'Qual é a quantidade em mm do item 19.08 na ET?', CONVERSION, None),
    'square_centimetres': ('3,4', 'm²', '1', 'cm²', 'Qual é a quantidade em cm² do item 19.08 na ET?', CONVERSION, None),
    'millilitres': ('8', 'litros', '10', 'mL', 'Quantos mililitros estão previstos para o item 19.08 na ET?', CONVERSION, None),
    'cubic_alias': ('3', 'm3', '2,25', 'm³', 'Quantos metros cúbicos a ET prevê para o item 19.08?', None, None),
    'gram_alias': ('0,5', 'gramas', '1', 'kg', 'Qual é o quantitativo em g do item 19.08 na ET?', None, None),
    'price_requires_source': ('0,5', 'gramas', '1', 'kg', 'Qual o preço unitário do item 19.08 em reais por grama?', 'gps_commercial_evidence_required', None),
}


def make_case(amount, unit, second, second_unit, overlap):
    documents, request, _ = fixture(amount, unit, amount, unit)
    document = documents[request['et']['document_id']]
    section = document['content']['sections'][0]
    section['content'] += f'\nItem 19.09: Serviço: revisão documental; Unidade: {second_unit}; Quantidade: {second}'
    if overlap:
        section['content'] += f'\nItem 19.08.1: Serviço: serviço auxiliar; Unidade: {unit}; Quantidade: {second}'
    return document


def run_cases(chat, cases):
    results = {}
    for key, (amount, unit, second, second_unit, question, reason, total) in cases.items():
        document = make_case(amount, unit, second, second_unit, key == 'overlapping_sum')
        pilot = GpsPilot(chat, lambda _: (document, 'et-juntas-ficticia.json'))
        result = pilot.answer(document['id'], document['updated_at'], question,
                              expected_document_sha256=gps_document_sha256(document))
        evidence = result.get('evidence', {}).get('unit', {})
        verified = result.get('reason') == reason and result['status'] == ('review' if reason else 'answered')
        if reason == CONVERSION:
            verified = (verified and evidence.get('ref') == '6' and f'Unidade: {unit};' in evidence.get('quote', '')
                        and 'equivalência documentada' in result['answer'])
        verified = verified and result.get('quantity_total', {}).get('text') == total
        results[key] = {'question': question, 'expected_reason': reason, 'expected_total': total,
                        'exact': verified, 'result': result}
        print(key, verified, result['answer'], flush=True)
    return results


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    profile = json.loads(args.profile.read_bytes())
    runtime = UnifiedKuma.from_profile(args.profile, profile)
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route
    groups = {label: run_cases(chat, cases) for label, cases in (('retest', CASES), ('reserve', RESERVE))}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': profile['checkpoint_sha256'],
              'benchmark_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
              'groups': {name: {'passed': sum(row['exact'] for row in rows.values()), 'cases': rows}
                         for name, rows in groups.items()}}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()

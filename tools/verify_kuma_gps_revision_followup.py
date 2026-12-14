"""Check whether GPS follow-up context survives or expires with the selected revision."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_pilot import GpsPilot
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


CODES = ('2.04', '2.4', '2.40')
LABELS = ('conferência de plantas', 'catalogação de fotografias', 'inventário de vitrines')


def export(quantities, order):
    et, ppu, _ = fixture('linha', SERVICES[0])
    scope = {code: f'Item {code}: Serviço: {label}; Unidade: lote; Quantidade: {amount}'
             for code, label, amount in zip(CODES, LABELS, quantities, strict=True)}
    amounts = dict(zip(CODES, quantities, strict=True))
    et['content']['sections'][5]['content'] = '\n'.join(scope[code] for code in order)
    ppu['status'] = 'approved'
    ppu['content']['sourceETRevision'] = revision(et)
    ppu['content']['ppu_items'] = [
        {'itemNumber': code, 'estimatedQuantity': amounts[code], 'unit': 'lote', 'sourceSection6Excerpt': scope[code]}
        for code in reversed(order)
    ]
    return et, ppu


def run(profile, source, output):
    active, previous = map(read, (profile, source))
    if not previous['complete'] or previous['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the archived revision sequence for the active checkpoint')
    runtime = UnifiedKuma.from_profile(profile, active)
    conversation = runtime.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route
    catalog = {}
    pilot = GpsPilot(conversation, catalog.__getitem__)
    cases = []

    def publish(pair):
        for doc in pair:
            catalog[doc['id']] = doc, doc['id'] + '-reserva-revisoes.json'

    def ask(name, doc, question, *, followup=None, expected_items=(), total=None, reason=None, retain_context=False):
        request = revision(doc)
        result = pilot.answer(request['document_id'], request['updated_at'], question,
                              followup=followup, expected_document_sha256=request['document_sha256'])
        if reason:
            passed = (result['status'] == 'review' and result.get('reason') == reason
                      and not {'evidence', 'items', 'quantity_total'}.intersection(result)
                      and result.get('followup') == (followup if retain_context else None))
        else:
            rows = result.get('items', [])
            observed = [(row['item'], row['evidence']['quantity']['text']) for row in rows]
            passed = (result['status'] == 'answered' and observed == list(expected_items)
                      and result['document']['document_sha256'] == request['document_sha256']
                      and result.get('followup', {}).get('items') == [item for item, _ in expected_items]
                      and result.get('quantity_total') == (None if total is None else {
                          'text': f'{total} lotes', 'items': [item for item, _ in expected_items]}))
        cases.append({'name': name, 'request': {**request, 'question': question, 'followup': followup},
                      'expected_items': list(expected_items), 'total': total, 'reason': reason, 'retain_context': retain_context,
                      'pass': passed, 'result': result})
        print(name, passed, result['status'], result.get('reason'), flush=True)
        return result.get('followup')

    previous_et, previous_ppu = old = export((4, 6, 3), CODES)
    revised_et, revised_ppu = current = export((8, 4, 1), (CODES[2], CODES[0], CODES[1]))
    et_list = 'Quais são as quantidades previstas para os itens 2.40, 2.04 e 2.4 na ET?'
    ppu_list = 'Quais são as quantidades previstas para os itens 2.40, 2.04 e 2.4 na PPU?'
    et_sum = 'Some as quantidades previstas desses três itens na ET.'
    ppu_sum = 'Some as quantidades previstas desses três itens na PPU.'
    et_expected = (('2.40', '3'), ('2.04', '4'), ('2.4', '6'))
    revised_expected = (('2.40', '1'), ('2.04', '8'), ('2.4', '4'))

    publish(old)
    et_context = ask('original_et', previous_et, et_list, expected_items=et_expected)
    ppu_context = ask('original_ppu', previous_ppu, ppu_list, expected_items=et_expected)
    ask('original_et_sum', previous_et, et_sum, followup=et_context, expected_items=et_expected, total=13)
    ask('original_ppu_sum', previous_ppu, ppu_sum, followup=ppu_context, expected_items=et_expected, total=13)
    ask('old_et_context_on_ppu', previous_ppu, ppu_sum, followup=et_context, reason='which_items')

    publish(current)
    ask('old_et_hash', previous_et, et_sum, followup=et_context, reason='gps_snapshot_mismatch')
    ask('old_ppu_hash', previous_ppu, ppu_sum, followup=ppu_context, reason='gps_snapshot_mismatch')
    ask('old_et_context_on_new_et', revised_et, et_sum, followup=et_context, reason='which_items')
    ask('old_ppu_context_on_new_ppu', revised_ppu, ppu_sum, followup=ppu_context, reason='which_items')
    new_et_context = ask('new_et_explicit_read', revised_et, et_list, followup=et_context, expected_items=revised_expected)
    new_ppu_context = ask('new_ppu_explicit_read', revised_ppu, ppu_list, followup=ppu_context, expected_items=revised_expected)
    ask('new_et_sum', revised_et, et_sum, followup=new_et_context, expected_items=revised_expected, total=13)
    ask('new_ppu_sum', revised_ppu, ppu_sum, followup=new_ppu_context, expected_items=revised_expected, total=13)
    retained_context = ask('actual_delivery', revised_ppu, 'Quantos lotes já foram entregues nesses três itens?',
                           followup=new_ppu_context, reason='execution_evidence_required', retain_context=True)
    ask('planned_after_execution_review', revised_ppu, ppu_sum, followup=retained_context,
        expected_items=revised_expected, total=13)

    publish(old)
    ask('reopened_et_sum', previous_et, et_sum, followup=et_context, expected_items=et_expected, total=13)
    ask('new_ppu_context_on_archived_ppu', previous_ppu, ppu_sum, followup=new_ppu_context, reason='which_items')
    passed = sum(case['pass'] for case in cases)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'timestamps_identical': len({doc['updated_at'] for doc in (*old, *current)}) == 1,
                          'passed': passed, 'total': len(cases), 'cases': cases,
                          'exports': {'original': old, 'revised': current}})
    print(f'GPS revision follow-up checks: {passed}/{len(cases)}', flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

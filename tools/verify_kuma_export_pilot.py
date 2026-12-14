"""Reload the active research checkpoint and check ET/PPU evidence end to end."""

import argparse
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.kuma_gps_pilot import quantity_review
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def request(document):
    return {'document_id': document['id'], 'updated_at': document['updated_at'],
            'document_sha256': gps_document_sha256(document)}


def verify_revision_link(runtime):
    et, _, fields = fixture('negrito', SERVICES[0])
    revision = deepcopy(et)
    revision['updated_at'] = '2026-12-13T17:00:00Z'
    scope = revision['content']['sections'][5]
    scope['content'] = scope['content'].replace('| 8 |', '| 9 |')
    assert scope['content'] != et['content']['sections'][5]['content']

    def proposal(source):
        return draft_gps_ppu(source, et_version={'expected_id': source['id'],
                                                 'expected_updated_at': source['updated_at'],
                                                 'source': 'et-secao6-ficticia.json'},
                             ppu_id='ppu-ficticia-revisoes', ppu_updated_at=source['updated_at'])

    def audit(source, ppu):
        document = ppu.get('document', ppu)
        catalog = {source['id']: (source, 'et-secao6-ficticia.json'),
                   document['id']: (ppu, 'ppu-ficticia-revisoes.json')}
        return quantity_review(runtime, catalog.__getitem__, {'kind': 'quantity_review', 'et': request(source),
                                                               'ppu': request(document)})

    original = proposal(et)
    flattened = {**original['document'], 'source_et': original['source_et']}
    checked = {'original': audit(et, original), 'stale_wrapped': audit(revision, original),
               'stale_flattened': audit(revision, flattened), 'stale_without_link': audit(revision, original['document']),
               'rebuilt': audit(revision, proposal(revision))}
    decisions = {key: checked[key]['status'] == 'checks_passed' and (
        checked[key]['items'][0]['et']['quantity']['text'], checked[key]['items'][0]['ppu']['quantity']['text']
    ) == (amount, amount) for key, amount in (('original', fields['et_quantity']), ('rebuilt', '9'))}
    for key in ('stale_wrapped', 'stale_flattened'):
        result = checked[key]
        decisions[key] = (result.get('reason') == 'gps_ppu_source_et_mismatch' and 'revisão' in result['answer']
                          and not {'items', 'learned_quantity_notes'} & result.keys())
    imported = checked['stale_without_link']
    decisions['stale_without_link'] = (imported['status'] == 'review' and not imported['learned_quantity_notes']
                                       and 'unconfirmed_ppu_source' in {row['code'] for row in imported['findings']}
                                       and any('Confirme o vínculo da PPU com a revisão da ET' in row['answer']
                                               for row in imported['review_notes']))
    return {'passed': sum(decisions.values()), 'checks': decisions, 'results': checked}


def verify_reordered_items(runtime, conversation):
    et, ppu, _ = fixture('linha', SERVICES[0])
    ppu['status'] = 'approved'
    specs = (
        ('1.1', 'inventário de mapas', '8', 11, 'ficha de inventário assinada'),
        ('1.01', 'catalogação de plantas', '3', 5, 'registro de catálogo revisado'),
        ('1.10', 'verificação de desenhos', '2', 2, 'lista de desenhos validada'),
    )
    scope, measurement, proposals = {}, {}, {}
    for code, service, count, proposed, receipt in specs:
        scope[code] = f'Item {code}: Serviço: {service}; Unidade: lote; Quantidade: {count}'
        measurement[code] = (f'Medição do item {code}: Unidade: lote; Evento: entrega; '
                             f'Evidência: {receipt}; Aceite: vistoria validada')
        proposals[code] = {'itemNumber': code, 'estimatedQuantity': proposed, 'unit': 'lote',
                           'sourceSection6Excerpt': scope[code]}
    proposals['1.01']['sourceSection6Excerpt'] = scope['1.1']
    et['content']['sections'][5]['content'] = '\n'.join(scope.values())
    et['content']['sections'][10]['content'] = '\n'.join(measurement[code] for code in ('1.01', '1.10', '1.1'))
    ppu['content']['ppu_items'] = [proposals[code] for code in ('1.10', '1.01', '1.1')]
    sources = {doc['id']: (doc, doc['id'] + '-multiplos.json') for doc in (et, ppu)}
    audit = quantity_review(runtime, sources.__getitem__, {'kind': 'quantity_review', 'et': request(et),
                                                            'ppu': request(ppu)})
    pilot = GpsPilot(conversation, sources.__getitem__)
    question = 'Liste as quantidades previstas para os itens 1.01, 1.1 e 1.10 na PPU.'
    quantities = pilot.answer(ppu['id'], ppu['updated_at'], question, expected_document_sha256=gps_document_sha256(ppu))
    repeated = pilot.answer(ppu['id'], ppu['updated_at'], 'Some as quantidades previstas desses três itens na PPU.',
                            followup=quantities.get('followup'), expected_document_sha256=gps_document_sha256(ppu))
    expected = {code: (count, str(proposed), receipt) for code, _, count, proposed, receipt in specs}
    actual = {row['item']: (row['et']['quantity']['text'], row['ppu']['quantity']['text'],
                            row['measurement']['evidence']['text']) for row in audit['items']}
    notes = audit['learned_quantity_notes']
    checks = {'row_identity': actual == expected,
              'misplaced_source': [(row['item'], row['code']) for row in audit['findings']
                                   if row['code'] == 'unconfirmed_ppu_source'] == [('1.01', 'unconfirmed_ppu_source')],
              'learned_note_scoped': set(notes) == {'1.1'} and '11 lotes' in notes['1.1'] and '8 lotes' in notes['1.1'],
              'conversation_order': [(row['item'], row['evidence']['quantity']['text'])
                                     for row in quantities.get('items', ())] == [('1.01', '5'), ('1.1', '11'), ('1.10', '2')],
              'conversation_sum': repeated.get('quantity_total') == {'text': '18 lotes', 'items': ['1.01', '1.1', '1.10']}}
    return {'checks': checks, 'passed': sum(checks.values()), 'audit': audit, 'quantities': quantities, 'sum': repeated}


def verify_partial_measurement(conversation):
    et, _, expected = fixture('negrito', SERVICES[0])
    section = et['content']['sections'][10]
    section['content'] = section['content'].replace(expected['receipt'], 'a confirmar')
    pilot = GpsPilot(conversation, lambda _: (et, 'et-parcial-ficticia.json'))

    def ask(question):
        return pilot.answer(et['id'], et['updated_at'], question, expected_document_sha256=gps_document_sha256(et))

    criterion = ask(f'Como será medido o item {ITEM}?')
    acceptance = ask(f'Qual a evidência de aceite do item {ITEM}?')
    execution = ask(f'Quantas turmas já foram medidas no item {ITEM}?')
    evidence = criterion.get('evidence', {})
    checks = {
        'criterion_pending': criterion['status'] == 'review'
        and criterion['measurement_review']['pending_fields'] == ['evidence'],
        'verified_fields_preserved': set(evidence) == {'unit', 'event', 'acceptance'}
        and all(span['ref'] == '11' and span['text'] in criterion['answer'] for span in evidence.values()),
        'acceptance_pending': acceptance.get('reason') == 'evidence_missing' and 'evidence' not in acceptance,
        'execution_unconfirmed': execution.get('reason') == 'execution_evidence_required' and 'evidence' not in execution,
    }
    return {'checks': checks, 'passed': sum(checks.values()), 'criterion': criterion,
            'acceptance': acceptance, 'execution': execution}


def verify_acceptance_table(conversation):
    et, _, _ = fixture('linha', SERVICES[0])
    et['content']['sections'][5]['content'] += '\nItem 2.4: Serviço: inventário; Unidade: lote; Quantidade: 9'
    expected = '| 2.04 | termo de vistoria | validação pela fiscalização |'
    section = et['content']['sections'][10]
    section['content'] = '\n'.join((
        '| Código do item | Documento comprobatório | Critério de aceite |', '| --- | --- | --- |',
        '| 2.4 | ficha de inventário | a confirmar |', expected,
    ))
    pilot = GpsPilot(conversation, lambda _: (et, 'et-aceite-ficticia.json'))

    def ask(question):
        return pilot.answer(et['id'], et['updated_at'], question, expected_document_sha256=gps_document_sha256(et))

    acceptance = ask('Qual é a evidência de aceite do item 2.04?')
    pending = ask('Qual é a evidência de aceite do item 2.4?')
    executed = ask('O item 2.04 passou na vistoria?')
    measurement = ask('Qual é o critério de medição do item 2.04?')
    checks = {
        'acceptance_with_quote': acceptance.get('evidence', {}).get('A', {}).get('quote') == expected
        and all(value in acceptance['answer'] for value in ('termo de vistoria', 'validação pela fiscalização')),
        'pending_condition': pending.get('reason') == 'evidence_missing' and 'evidence' not in pending,
        'execution_evidence': executed.get('reason') == 'execution_evidence_required' and 'evidence' not in executed,
        'measurement_not_assumed': measurement.get('reason') == 'evidence_missing' and 'evidence' not in measurement,
    }
    return {'checks': checks, 'passed': sum(checks.values()), 'acceptance': acceptance, 'pending': pending,
            'execution': executed, 'measurement': measurement}


def verify_item_coverage(runtime):
    et, ppu, expected = fixture('linha', SERVICES[0])
    et['content']['sections'][5]['content'] += '\nItem 2.4: Serviço: inventário; Unidade: lote; Quantidade: 3'
    criterion = ('Medição do item 2.4: Unidade: lote; Evento: entrega; '
                 'Evidência: ficha de inventário; Aceite: vistoria validada')
    et['content']['sections'][10]['content'] += '\n' + criterion
    ppu['content']['ppu_items'].insert(0, {'itemNumber': '2.40', 'estimatedQuantity': 9, 'unit': 'lote'})
    sources = {doc['id']: (doc, doc['id'] + '-cobertura.json') for doc in (et, ppu)}
    audit = quantity_review(runtime, sources.__getitem__, {'kind': 'quantity_review', 'et': request(et),
                                                            'ppu': request(ppu)})
    rows = {row['item']: row for row in audit['items']}
    findings = {(row['item'], row['code']) for row in audit['findings']}
    checks = {
        'omission': rows['2.4']['status'] == 'missing_ppu_item' and rows['2.4']['et']['quantity']['text'] == '3',
        'retained_measurement': rows['2.4'].get('measurement', {}).get('evidence', {}).get('quote') == criterion
        and ('2.4', 'unanchored_measurement') not in findings,
        'unsupported_proposal': rows['2.40']['status'] == 'unanchored_item' and not rows['2.40']['et']
        and rows['2.40']['ppu']['quantity']['text'] == '9',
        'scoped_quantity_note': set(audit['learned_quantity_notes']) == {ITEM}
        and expected['et_quantity'] in audit['learned_quantity_notes'][ITEM],
    }
    return {'checks': checks, 'passed': sum(checks.values()), 'audit': audit}


def verify_incorporated_activity(runtime):
    et, ppu, _ = fixture('linha', SERVICES[0])
    clause = 'O acondicionamento de atas está incorporado ao item 2.04.'
    et['content']['sections'][5]['content'] += '\n' + clause
    ppu['content']['ppu_items'].extend((
        {'itemNumber': '2.05', 'description': 'acondicionamento de atas', 'estimatedQuantity': 8, 'unit': 'turma'},
        {'itemNumber': '2.06', 'description': 'acondicionamento de livros', 'estimatedQuantity': 3, 'unit': 'lote'},
    ))

    def compare(source, proposal):
        sources = {doc['id']: (doc, doc['id'] + '-atividade.json') for doc in (source, proposal)}
        return quantity_review(runtime, sources.__getitem__, {'kind': 'quantity_review', 'et': request(source),
                                                                'ppu': request(proposal)})

    actual = compare(et, ppu)
    example = deepcopy(et)
    example['content']['sections'][5]['content'] = example['content']['sections'][5]['content'].replace(
        clause, f'```\n{clause}\n```')
    ignored = compare(example, ppu)
    ambiguous = deepcopy(et)
    alternate = 'O acondicionamento de atas está incorporado ao item 2.07.'
    ambiguous['content']['sections'].append({'number': '6.1', 'status': 'approved', 'content':
                                             'Item 2.07: Serviço: vistoria de caixas; Unidade: lote; Quantidade: 2\n'
                                             + alternate})
    conflict = compare(ambiguous, ppu)
    clashes = [row for row in conflict['findings'] if row['code'] == 'incorporated_activity_conflicting_parents']
    matched = [row for row in actual['findings'] if row['code'] == 'incorporated_activity_separate_ppu']
    checks = {
        'references_parent_and_source': len(matched) == 1 and matched[0]['item'] == '2.05'
        and matched[0].get('parent_item') == ITEM and matched[0].get('quote') == clause,
        'similar_activity_not_inferred': all(row['item'] != '2.06' for row in matched),
        'fenced_example_ignored': not any(row['code'] == 'incorporated_activity_separate_ppu' for row in ignored['findings']),
        'correct_quantity_note_preserved': set(actual['learned_quantity_notes']) == {ITEM},
        'ambiguous_parents_cited': len(clashes) == 1 and clashes[0]['item'] == '2.05'
        and [(row['parent_item'], row['ref'], row['quote']) for row in clashes[0]['candidates']]
        == [(ITEM, '6', clause), ('2.07', '6.1', alternate)],
        'no_parent_chosen_on_conflict': not any(row['code'] == 'incorporated_activity_separate_ppu'
                                               for row in conflict['findings'])
        and set(conflict['learned_quantity_notes']) == {ITEM},
    }
    return {'checks': checks, 'passed': sum(checks.values()), 'audit': actual, 'fenced_example': ignored,
            'conflicting_parents': conflict}


def verify_quantity_formats(runtime):
    cases = (
        ('comma_and_json_decimal', '2,500', Decimal('2.5'), 'matched_quantity', None),
        ('grouped_and_json_decimal', '1.234,50', Decimal('1234.50'), 'matched_quantity', None),
        ('machine_text_and_comma', '2.50', '2,50', 'matched_quantity', None),
        ('ambiguous_et', '1.234', 1234, 'quantity_unconfirmed', 'et'),
        ('ambiguous_ppu', '1,234', '1.234', 'quantity_unconfirmed', 'ppu'),
        ('verified_difference', '2,500', Decimal('2.75'), 'quantity_conflict', None),
    )
    results = {}
    for name, et_amount, ppu_amount, expected_status, ambiguous_role in cases:
        et, ppu, _ = fixture('linha', SERVICES[0])
        row = ppu['content']['ppu_items'][0]
        scope = et['content']['sections'][5]
        scope['content'] = scope['content'].replace('Quantidade: 8', f'Quantidade: {et_amount}')
        row.update(estimatedQuantity=ppu_amount, sourceSection6Excerpt=scope['content'])
        sources = {doc['id']: (doc, f'{name}-{doc["id"]}.json') for doc in (et, ppu)}
        audit = quantity_review(runtime, sources.__getitem__, {'kind': 'quantity_review', 'et': request(et),
                                                                'ppu': request(ppu)})
        measured, = audit['items']
        correct = measured['status'] == expected_status
        if ambiguous_role:
            finding = next(f for f in audit['findings'] if f['code'] == 'quantity_unconfirmed')
            number = finding.get('quantity_review', {}).get(ambiguous_role, {})
            raw = et_amount if ambiguous_role == 'et' else ppu_amount
            correct &= (number.get('raw'), number.get('status')) == (raw, 'ambiguous_format')
            correct &= not audit['learned_quantity_notes']
        elif expected_status == 'quantity_conflict':
            correct &= ITEM in audit['learned_quantity_notes']
        else:
            correct &= not audit['learned_quantity_notes'] and measured['et']['quantity']['quote'] == scope['content']
        results[name] = {'exact': correct, 'audit': audit}
    return {'passed': sum(row['exact'] for row in results.values()), 'cases': results}


def run(profile_path, output):
    profile = read(profile_path)
    runtime = UnifiedKuma.from_profile(profile_path, profile)
    conversation = runtime.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route
    scenarios = {}
    for layout, service in zip(('negrito', 'abreviada', 'rotulos_estendidos', 'sublinhado'), SERVICES, strict=True):
        et, ppu, expected = fixture(layout, service)

        sources = {doc['id']: (doc, f'{layout}-{doc["id"]}.json') for doc in (et, ppu)}
        pilot = GpsPilot(conversation, sources.__getitem__)
        measured = pilot.answer(et['id'], et['updated_at'], f'Quais os critérios de medição do item {ITEM}?',
                                expected_document_sha256=gps_document_sha256(et))
        pair = {'kind': 'quantity_review', 'et': request(et), 'ppu': request(ppu)}
        review = quantity_review(runtime, sources.__getitem__, pair)
        note = review['learned_quantity_notes'].get(ITEM)
        if expected['status'] == 'quantity_conflict':
            assert note and expected['et_quantity'] in note and expected['ppu_quantity'] in note, review
        else:
            assert note is None, review
        assert measured['status'] == 'answered' and measured['route'] == 'IM', measured
        assert all(span['quote'] == expected['measurement_quote'] and span['ref'] == expected['measurement_ref']
                   for span in measured['evidence'].values()), measured
        assert measured['evidence']['evidence']['text'] == expected['receipt'], measured
        old = deepcopy(pair)
        old['ppu']['document_sha256'] = 'f' * 64
        refusal = quantity_review(runtime, sources.__getitem__, old)
        assert refusal['reason'] == 'gps_snapshot_mismatch', refusal
        scenarios[layout] = {'measurement': measured, 'review': review, 'stale': refusal}
        write_report(output, {'version': profile['version'], 'checkpoint_sha256': profile['checkpoint_sha256'],
                              'scenarios': scenarios, 'complete': False})
        print(layout, measured['route'], review['items'][0]['status'], flush=True)

    et, ppu, _ = fixture('negrito', SERVICES[0])
    body = et['content']['sections'][10]
    copy = {**body, 'content': body['content'].replace(SERVICES[0][-1], 'termo alternativo de transferência')}
    et['content']['sections'].append(copy)
    sources = {doc['id']: (doc, 'duplicada-' + doc['id'] + '.json') for doc in (et, ppu)}
    pilot = GpsPilot(conversation, sources.__getitem__)
    result = pilot.answer(et['id'], et['updated_at'], f'Qual é o critério de medição do item {ITEM}?',
                          expected_document_sha256=gps_document_sha256(et))
    assert result['reason'] == 'gps_conflicting_section', result
    review = quantity_review(runtime, sources.__getitem__,
                             {'kind': 'quantity_review', 'et': request(et), 'ppu': request(ppu)})
    item, = review['items']
    assert 'measurement' not in item and item['status'] == 'quantity_conflict', item
    assert {row['code'] for row in review['findings'] if row['item'] == ITEM} == {
        'conflicting_et_section', 'quantity_conflict',
    }, review

    et, ppu, _ = fixture('negrito', SERVICES[0])
    section = et['content']['sections'][10]
    section['content'] = section['content'].replace('| turma |', '| hora |')
    ppu['content']['ppu_items'][0]['unit'] = 'hora'
    sources = {doc['id']: (doc, 'unidades-' + doc['id'] + '.json') for doc in (et, ppu)}
    pilot = GpsPilot(conversation, sources.__getitem__)
    units_result = pilot.answer(et['id'], et['updated_at'], f'Qual o critério de medição do item {ITEM}?',
                                expected_document_sha256=gps_document_sha256(et))
    assert units_result['measurement_review']['code'] == 'measurement_unit_conflict', units_result
    units_review = quantity_review(runtime, sources.__getitem__,
                                   {'kind': 'quantity_review', 'et': request(et), 'ppu': request(ppu)})
    finding, = [row for row in units_review['findings'] if row['code'] == 'measurement_unit_conflict']
    assert not units_review['learned_quantity_notes'], units_review
    assert finding['units']['et_scope']['text'] == 'turma' and finding['units']['measurement']['text'] == 'hora'

    et, ppu, expected = fixture('negrito', SERVICES[0])
    ppu['status'] = 'approved'
    et['content']['ppu_items'] = deepcopy(ppu['content']['ppu_items'])
    ppu['content']['sections'] = deepcopy(et['content']['sections'])
    sources = {doc['id']: (doc, 'mista-' + doc['id'] + '.json') for doc in (et, ppu)}
    pilot = GpsPilot(conversation, sources.__getitem__)

    def answer_quantity(document, name):
        return pilot.answer(document['id'], document['updated_at'],
                            f'Qual é a quantidade prevista na {name} para o item {ITEM}?',
                            expected_document_sha256=gps_document_sha256(document))

    scoped = answer_quantity(et, 'ET')
    proposed = answer_quantity(ppu, 'PPU')
    assert scoped['status'] == 'answered' and proposed['status'] == 'answered', (scoped, proposed)
    et_span, ppu_span = scoped['evidence']['quantity'], proposed['evidence']['quantity']
    assert (et_span['text'], et_span['quote'], et_span['ref'], et_span['source']) == (
        expected['et_quantity'], expected['scope_quote'], '6', sources[et['id']][1],
    ), scoped
    assert (ppu_span['text'], ppu_span['ref'], ppu_span['source']) == (
        expected['ppu_quantity'], f'Item {ITEM} / quantidade', sources[ppu['id']][1],
    ), proposed
    cross = {'et_request_on_ppu': answer_quantity(ppu, 'ET'), 'ppu_request_on_et': answer_quantity(et, 'PPU')}
    assert all(row['reason'] == 'gps_quantity_source_mismatch' and 'evidence' not in row
               for row in cross.values()), cross
    comparison = pilot.answer(et['id'], et['updated_at'],
                              f'Compare os quantitativos do item {ITEM} na ET e na PPU.')
    assert comparison['reason'] == 'gps_quantity_pair_required' and 'evidence' not in comparison, comparison
    et['content']['sections'][5]['status'] = 'pending'
    pending = answer_quantity(et, 'ET')
    assert pending['reason'] == 'gps_et_scope_unavailable' and 'evidence' not in pending, pending
    revisions = verify_revision_link(runtime)
    linked = verify_reordered_items(runtime, conversation)
    partial = verify_partial_measurement(conversation)
    acceptance = verify_acceptance_table(conversation)
    coverage = verify_item_coverage(runtime)
    activities = verify_incorporated_activity(runtime)
    formats = verify_quantity_formats(runtime)
    complete = (all(all(group['checks'].values()) for group in (revisions, linked, partial, acceptance, coverage, activities))
                and formats['passed'] == len(formats['cases']))
    write_report(output, {'version': profile['version'], 'checkpoint_sha256': profile['checkpoint_sha256'],
                          'scenarios': scenarios, 'conflicting_measurement': {'measurement': result, 'review': review},
                          'conflicting_units': {'measurement': units_result, 'review': units_review},
                          'mixed_document': {'et_quantity': scoped, 'ppu_quantity': proposed, 'pending_et': pending,
                                             **cross, 'comparison': comparison},
                          'revision_link': revisions, 'reordered_items': linked, 'partial_measurement': partial,
                          'acceptance_table': acceptance, 'item_coverage': coverage, 'incorporated_activity': activities,
                          'quantity_formats': formats, 'complete': complete})
    print('duplicada', result['reason'], item['status'], flush=True)
    print('unidades', units_result['measurement_review']['code'],
          units_review['items'][0]['status'], flush=True)
    print('documento_misto', et_span['text'], ppu_span['text'], pending['reason'], flush=True)
    print('revisoes', revisions['passed'], '/', len(revisions['checks']), flush=True)
    print('itens reordenados', linked['passed'], '/', len(linked['checks']), flush=True)
    print('medicao parcial', partial['passed'], '/', len(partial['checks']), flush=True)
    print('tabela de aceite', acceptance['passed'], '/', len(acceptance['checks']), flush=True)
    print('cobertura dos itens', coverage['passed'], '/', len(coverage['checks']), flush=True)
    print('atividade incorporada', activities['passed'], '/', len(activities['checks']), flush=True)
    print('formato numerico', formats['passed'], '/', len(formats['cases']), flush=True)
    return complete


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    if not run(args.profile, args.output):
        raise SystemExit(1)


if __name__ == '__main__':
    main()

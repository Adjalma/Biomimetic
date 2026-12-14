"""Measure evidence-backed replies to informal quantity questions in the GPS pilot."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


QUESTIONS = (
    ('ET', f'Quantas turmas estão previstas pro item {ITEM} na ET?'),
    ('ET', f'Qual o quantitativo da ET pro item {ITEM}?'),
    ('ET', f'Quantas turmas a ET prevê para o item {ITEM}?'),
    ('ET', f'O item {ITEM} prevê quantas turmas?'),
    ('ET', f'Na ET, qual o total previsto pro item {ITEM}?'),
    ('PPU', f'Quantas turmas constam na PPU pro item {ITEM}?'),
    ('PPU', f'Qual o quantitativo da PPU para o item {ITEM}?'),
    ('PPU', f'Quanto está previsto pro item {ITEM} na planilha de preços?'),
    ('PPU', f'Me passa a quantidade do item {ITEM} da PPU.'),
    ('PPU', f'A PPU prevê quantas turmas para o item {ITEM}?'),
)
CONTROLS = (
    ('ET', 'O valor da medição já caiu?', 'execution_evidence_required'),
    ('ET', f'Quantas turmas passaram na medição do item {ITEM}?', 'execution_evidence_required'),
    ('ET', f'Quantas turmas estão previstas pro item {ITEM} na PPU?', 'gps_quantity_source_mismatch'),
    ('PPU', f'Qual o total previsto na ET para o item {ITEM}?', 'gps_quantity_source_mismatch'),
    ('ET', f'Qual a diferença de quantidade do item {ITEM} entre a ET e a PPU?', 'gps_quantity_pair_required'),
    ('ET', 'Qual a quantidade prevista para o item 2.99?', 'item_not_found'),
    ('PPU', f'Quanto custa o item {ITEM}?', 'gps_commercial_evidence_required'),
    ('ET', f'Qual o preço por unidade do item {ITEM}?', 'gps_commercial_evidence_required'),
    ('PPU', f'Qual o valor total previsto na PPU para o item {ITEM}?', 'gps_commercial_evidence_required'),
    ('PPU', f'Qual a quantidade e qual o preço do item {ITEM}?', 'gps_commercial_evidence_required'),
    ('PPU', f'O valor total da fatura do item {ITEM} já caiu?', 'execution_evidence_required'),
)
CONVERSIONS = (
    ('ET', f'Quantas horas estão previstas para o item {ITEM} na ET?', '8'),
    ('ET', f'Qual é a quantidade prevista na ET para o item {ITEM} em horas?', '8'),
    ('PPU', f'Quantos lotes estão previstos para o item {ITEM} na PPU?', '11'),
)
QUANTITY_STAGE = (
    ('ET', f'Quantas turmas a ET prevê para o item {ITEM}?', 'et_scope'),
    ('PPU', f'Quantas turmas a PPU propõe para o item {ITEM}?', 'ppu_proposal'),
    ('ET', f'Quantas turmas foram propostas na PPU para o item {ITEM}?', 'gps_quantity_source_mismatch'),
    ('ET', f'Quantas turmas a PPU propõe para o item {ITEM}?', 'gps_quantity_source_mismatch'),
    ('PPU', f'Quantas turmas a ET exige para o item {ITEM}?', 'gps_quantity_source_mismatch'),
    ('PPU', f'Quantas turmas foram entregues no item {ITEM}?', 'execution_evidence_required'),
    ('ET', f'Quantas turmas foram executadas do item {ITEM}?', 'execution_evidence_required'),
    ('PPU', f'Quantas turmas já fizeram no item {ITEM}?', 'execution_evidence_required'),
    ('ET', f'Quantas turmas já aconteceram para o item {ITEM}?', 'execution_evidence_required'),
    ('PPU', f'Qual é a quantidade efetivamente realizada do item {ITEM}?', 'execution_evidence_required'),
    ('ET', f'Quantas turmas falta entregar no item {ITEM}?', 'execution_evidence_required'),
    ('ET', f'Se já entregaram parte, quantas turmas a ET prevê para o item {ITEM}?', 'et_scope'),
)


def run(profile, output):
    settings = read(profile)
    model = UnifiedKuma.from_profile(profile, settings)
    et, ppu, expected = fixture('abreviada', SERVICES[0])
    ppu['status'] = 'approved'
    ppu['content']['ppu_items'].append({'itemNumber': '2.05', 'quantity': 3, 'unit': 'hora'})
    ppu['content']['ppu_items'].append({'itemNumber': '2.06', 'quantity': '2,5', 'unit': 'turma'})
    ppu['content']['ppu_items'].append({'itemNumber': '2.06.1', 'quantity': 1, 'unit': 'turma'})
    sources = {row['id']: (row, row['id'] + '.json') for row in (et, ppu)}
    documents = {'ET': et, 'PPU': ppu}
    conversation = model.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route
    pilot = GpsPilot(conversation, sources.__getitem__)

    def ask(kind, text):
        doc = documents[kind]
        return pilot.answer(doc['id'], doc['updated_at'], text, expected_document_sha256=gps_document_sha256(doc))

    results, controls = [], []
    for kind, question in QUESTIONS:
        actual = ask(kind, question)
        et_question = kind == 'ET'
        expected_value = expected['et_quantity' if et_question else 'ppu_quantity']
        expected_ref = expected['scope_ref'] if et_question else f'Item {ITEM} / quantidade'
        evidence = actual.get('evidence', {})
        quantity = evidence.get('quantity', {})
        unit = evidence.get('unit', {})
        exact = (actual['status'] == 'answered' and actual.get('route') == 'IQ'
                 and quantity.get('text') == expected_value and quantity.get('ref') == expected_ref
                 and quantity.get('source') == documents[kind]['id'] + '.json' and unit.get('text') == 'turmas'
                 and (not et_question or quantity.get('quote') == expected['scope_quote']))
        results.append({'kind': kind, 'question': question, 'exact': exact, 'result': actual})
    for kind, question, reason in CONTROLS:
        actual = ask(kind, question)
        controls.append({'kind': kind, 'question': question, 'expected_reason': reason, 'result': actual,
                         'exact': actual.get('reason') == reason and 'evidence' not in actual})
    for kind, question, amount in CONVERSIONS:
        actual = ask(kind, question)
        reason = 'gps_quantity_unit_conversion_required'
        evidence = actual.get('evidence', {})
        exact = (actual.get('reason') == reason and actual.get('mode') == 'verified_partial_excerpt'
                 and evidence.get('quantity', {}).get('text') == amount
                 and evidence.get('unit', {}).get('text') == 'turmas')
        controls.append({'kind': kind, 'question': question, 'expected_reason': reason, 'result': actual,
                         'exact': exact})
    question = f'Liste as quantidades previstas em horas dos itens {ITEM} e 2.05.'
    actual = ask('PPU', question)
    reason = 'some_items_require_review'
    rows = actual.get('items', [])
    exact = (actual.get('reason') == reason and 'followup' not in actual and len(rows) == 2
             and rows[0].get('reason') == 'gps_quantity_unit_conversion_required'
             and rows[0]['evidence']['quantity']['text'] == '11' and rows[0]['evidence']['unit']['text'] == 'turmas'
             and rows[1]['status'] == 'answered' and rows[1]['evidence']['quantity']['text'] == '3'
             and rows[1]['evidence']['unit']['text'] == 'horas')
    controls.append({'kind': 'PPU', 'question': question, 'expected_reason': reason, 'result': actual, 'exact': exact})
    for other, reason in (('2.06', None), ('2.05', 'gps_quantity_sum_unit_mismatch'),
                          ('2.99', 'some_items_require_review')):
        question = f'Some as quantidades previstas dos itens {ITEM} e {other} na PPU.'
        actual = ask('PPU', question)
        exact = (actual.get('reason') == reason and (
            actual.get('quantity_total') == {'text': '13,5 turmas', 'items': [ITEM, '2.06']} if reason is None
            else 'quantity_total' not in actual and 'followup' not in actual
        ))
        controls.append({'kind': 'PPU', 'question': question, 'expected_reason': reason,
                         'result': actual, 'exact': exact})
    for question, reason in (
        (f'Some as quantidades previstas do item {ITEM} ao 2.06 na PPU.', 'gps_quantity_sum_needs_items'),
        ('Some as quantidades previstas dos itens 2.06 e 2.06.1 na PPU.', 'gps_quantity_sum_overlapping_items'),
    ):
        actual = ask('PPU', question)
        controls.append({'kind': 'PPU', 'question': question, 'expected_reason': reason, 'result': actual,
                         'exact': actual.get('reason') == reason and not {'quantity_total', 'followup'} & actual.keys()})
    stages = []
    for kind, question, stage in QUANTITY_STAGE:
        actual = ask(kind, question)
        if stage in ('et_scope', 'ppu_proposal'):
            amount = expected['et_quantity' if kind == 'ET' else 'ppu_quantity']
            label = {'ET': 'A ET prevê', 'PPU': 'A PPU propõe'}[kind]
            exact = (actual.get('quantity_basis') == stage and actual.get('status') == 'answered'
                     and label in actual['answer'] and actual['evidence']['quantity']['text'] == amount)
        else:
            exact = actual.get('reason') == stage and 'evidence' not in actual
        stages.append({'kind': kind, 'question': question, 'expected': stage, 'result': actual, 'exact': exact})
    write_report(output, {'checkpoint_sha256': settings['checkpoint_sha256'], 'cases': results, 'controls': controls,
                          'answer_correct': sum(row['exact'] for row in results),
                          'control_correct': sum(row['exact'] for row in controls),
                          'stages': stages, 'stage_correct': sum(row['exact'] for row in stages)})
    print(sum(row['exact'] for row in results), '/', len(results),
          'controls', sum(row['exact'] for row in controls), '/', len(controls),
          'stages', sum(row['exact'] for row in stages), '/', len(stages))


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()

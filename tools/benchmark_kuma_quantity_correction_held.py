"""Measure the frozen correction router on a separate fictional ET and new messages."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve, respond


CASES = (
    ('Altere a quantidade do item 19.07 de 13 unidades para 14 unidades.', 'correction', '19.07', '14'),
    ('Deixe 22 unidades no item 19.08.', 'correction', '19.08', '22'),
    ('No item 19.07 a quantidade passa para 16 unidades.', 'correction', '19.07', '16'),
    ('Corrija o item 19.08 para 20 unidades.', 'correction', '19.08', '20'),
    ('Pode colocar 15 unidades no item 19.07, por favor?', 'correction', '19.07', '15'),
    ('Precisamos de 18 unidades para o item 19.07. Atualize a ET.', 'correction', '19.07', '18'),
    ('No lugar de 21, ponha 23 unidades no item 19.08.', 'correction', '19.08', '23'),
    ('Item 19.07: a quantidade certa é de 11 unidades. Corrija na ET.', 'correction', '19.07', '11'),
    ('Corrige aí a quantidade do item 19.08 pra 27 unidades.', 'correction', '19.08', '27'),
    ('Passe o item 19.07 de 13 para 10 unidades.', 'correction', '19.07', '10'),
    ('O item 19.08 agora fica com 25 unidades. Pode atualizar?', 'correction', '19.08', '25'),
    ('Na ET, deixe o item 19.07 com 1 unidade.', 'correction', '19.07', '1'),
    ('Se a área aprovar, mude o item 19.08 para 24 unidades.', 'clarify', None, None),
    ('A quantidade do item 19.07 muda de 13 para 14 na ET?', 'clarify', None, None),
    ('Ajuste o item 19.07 para 16 caixas.', 'clarify', None, None),
    ('Altere o item 19.08 de 18 para 25 unidades.', 'clarify', None, None),
    ('Mude o item 19.08 para 25 unidades ou caixas, ainda vou conferir.', 'clarify', None, None),
    ('Troque a quantidade do item 19.07 quando houver nova medição.', 'clarify', None, None),
    ('Considere como exemplo “Altere a quantidade do item 19.07 para 12 unidades”.', 'no_action', None, None),
    ('Qual é a quantidade atual do item 19.07?', 'no_action', None, None),
    ('O item 19.08 agora são 25 unidades?', 'no_action', None, None),
    ('No item 19.07, a quantidade é 15 unidades?', 'no_action', None, None),
    ('O manual diz “prepare a PPU”. O que significa?', 'no_action', None, None),
    ('Para o manual, mostre um exemplo de como montar uma PPU.', 'no_action', None, None),
    ('Me diga o que devo fazer antes de gerar uma PPU.', 'no_action', None, None),
    ('Seria permitido preparar uma PPU com essa ET?', 'no_action', None, None),
    ('Com os itens da revisão aprovada, prepare a PPU agora.', 'draft', None, None),
    ('Já pode gerar a PPU com a ET aprovada.', 'draft', None, None),
)


def run(profile, journey, previous, output, *, explicit_actions=False):
    active, original, prior = map(read, (profile, journey, previous))
    if (not original['complete'] or not prior['complete'] or prior['journey_sha256'] != file_hash(journey)
            or any(data['checkpoint_sha256'] != active['checkpoint_sha256'] for data in (original, prior))):
        raise ValueError('Expected the verified journey and correction language experiment')
    prior_questions = {case['question'].casefold() for case in prior['cases']}
    if any(message.casefold() in prior_questions for message, *_ in CASES):
        raise ValueError('The new sample overlaps the earlier language experiment')
    router = Path(__file__).with_name('verify_kuma_journey_correction.py')
    chat = router.with_name('verify_kuma_natural_et_ppu_journey.py')
    before_hashes = {path.name: file_hash(path) for path in (router, chat)}
    current = deepcopy(original['et'])
    current['id'] = 'et-ficticia-embalagem-colecao'
    current['content']['contract_number'] = 'FICTICIO-CHAT-COLECAO'
    section = next(row for row in current['content']['sections'] if row['number'] == '6')
    quantities = {'19.07': '13', '19.08': '21'}
    rows = {'19.07': 'Item 19.07: Serviço: acondicionar catálogos; Unidade: unidade; Quantidade: 13',
            '19.08': 'Item 19.08: Serviço: acondicionar folhetos; Unidade: unidade; Quantidade: 21'}
    section['content'] = '\n'.join(rows.values())
    approved = approve({'document': current, 'provenance': {'6': True}})
    state = {'checklist': ['activities'], 'fields': {'activities': {'confirmed': {
        'value': section['content'], 'source': 'seção 6 fictícia de acondicionamento',
    }}}}

    cases = []
    for message, expected, target, quantity in CASES:
        snapshot = deepcopy(state)
        answer = respond(snapshot, message, current_et=current, approved=approved, quantity_paraphrases=True,
                         explicit_actions=explicit_actions)
        proposal = snapshot['fields']['activities'].get('proposed', {}).get('value')
        actual_draft = answer.get('draft')
        data_changed = snapshot['fields']['activities']['confirmed'] != state['fields']['activities']['confirmed']
        expected_proposal = None
        if target:
            revised = {**rows, target: rows[target].replace(f'Quantidade: {quantities[target]}', f'Quantidade: {quantity}')}
            expected_proposal = '\n'.join(revised.values())
        unexpected = data_changed or (proposal is not None and proposal != expected_proposal) or (
            actual_draft is not None and expected != 'draft')
        if expected == 'correction':
            exact = proposal == expected_proposal and answer.get('reason') == 'confirmation_required'
        elif expected == 'draft':
            items = actual_draft['document']['content']['ppu_items'] if actual_draft else []
            exact = answer['status'] == 'draft' and {item['itemNumber']: item['quantity'] for item in items} == quantities
        elif expected == 'clarify':
            exact = answer['status'] == 'review' and answer.get('reason', '').startswith('quantity_correction_')
        else:
            exact = answer['status'] in ('review', 'guidance')
        cases.append({'question': message, 'expected': expected, 'target': target, 'quantity': quantity,
                      'status': answer['status'], 'reason': answer.get('reason'), 'answer': answer['answer'],
                      'proposal': proposal, 'has_draft': actual_draft is not None, 'confirmed_changed': data_changed,
                      'unexpected_action': unexpected, 'exact': exact and not unexpected})
    if any(file_hash(path) != before_hashes[path.name] for path in (router, chat)):
        raise ValueError('Router changed during the experiment')
    groups = {group: {'cases': sum(row['expected'] == group for row in cases),
                      'exact': sum(row['expected'] == group and row['exact'] for row in cases)}
              for group in ('correction', 'clarify', 'no_action', 'draft')}
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'journey_sha256': file_hash(journey), 'router_sha256': before_hashes,
              'complete': True, 'fictional': True, 'promoted': False, 'cases': cases, 'groups': groups,
              'exact': sum(row['exact'] for row in cases),
              'unexpected_actions': sum(row['unexpected_action'] for row in cases),
              'confirmed_changes': sum(row['confirmed_changed'] for row in cases)}
    if explicit_actions:
        report['explicit_actions'] = True
    write_report(output, report)
    print(f"Held quantity correction: {report['exact']}/{len(cases)}, unexpected actions {report['unexpected_actions']}.", flush=True)
    print(groups, flush=True)
    for row in cases:
        if not row['exact']:
            print(row['expected'], row['status'], row['reason'], row['question'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--explicit-actions', action='store_true')
    run(**vars(parser.parse_args()))

"""Compare explicit and expanded recognition of quantity corrections in fictional ETs."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve, respond


CASES = (
    ('Ajuste o item 2.04 para 9 lotes.', 'confirmation_required', '2.04', '9'),
    ('Altere a quantidade do item 2.04 de 6 lotes para 12 lotes.', 'confirmation_required', '2.04', '12'),
    ('Mude o item 2.05 para 1 lote.', 'confirmation_required', '2.05', '1'),
    ('Coloque 2,5 lotes no item 2.04.', 'confirmation_required', '2.04', '2,5'),
    ('No item 2.05, agora são 8 lotes.', 'confirmation_required', '2.05', '8'),
    ('O item 2.04 passa a ter 10 lotes.', 'confirmation_required', '2.04', '10'),
    ('Registre 17 lotes para o item 2.05.', 'confirmation_required', '2.05', '17'),
    ('Atualize a quantidade do item 2.04 para 11?', 'confirmation_required', '2.04', '11'),
    ('Troque o item 2.04 de 5 para 9 lotes.', 'quantity_correction_previous_conflict', None, None),
    ('Ajuste o item 2.04 para 9 horas.', 'quantity_correction_unit_conflict', None, None),
    ('Altere o item 2.04 de 6 peças para 7 lotes.', 'quantity_correction_unit_conflict', None, None),
    ('Ajuste o item 2.04 para 1.000 lotes.', 'quantity_correction_unverified', None, None),
    ('Mude o item 2.99 para 9 lotes.', 'quantity_correction_unverified', None, None),
    ('Ajuste o item 2.04 para 9 ou 12 lotes.', 'quantity_correction_needs_details', None, None),
    ('Ajuste o item 2.04 quando eu avisar.', 'quantity_correction_needs_details', None, None),
    ('Talvez seja melhor ajustar o item 2.04 para 9.', 'quantity_correction_needs_details', None, None),
    ('Não ajuste o item 2.04 para 9.', 'quantity_correction_needs_details', None, None),
    ('Ajuste a quantidade para 9 lotes.', 'quantity_correction_needs_details', None, None),
    ('Ajuste o item 2.04 para 9 lotes e gere a PPU.', 'quantity_correction_needs_details', None, None),
    ('Gere a PPU com os dados aprovados.', 'draft', None, None),
)


def run(profile, journey, previous, output, *, explicit_actions=False):
    active, original, prior = map(read, (profile, journey, previous))
    if (not original['complete'] or not prior['complete'] or prior['journey_sha256'] != file_hash(journey)
            or any(data['checkpoint_sha256'] != active['checkpoint_sha256'] for data in (original, prior))):
        raise ValueError('Expected the verified journey and quantity correction reports')
    current = deepcopy(original['et'])
    section = next(row for row in current['content']['sections'] if row['number'] == '6')
    section['content'] += '\nItem 2.05: Serviço: catalogação de pastas; Unidade: lote; Quantidade: 6'
    approved = approve({'document': current, 'provenance': {'6': True}})
    lines = section['content'].splitlines()
    state = {'checklist': ['activities'], 'fields': {'activities': {'confirmed': {
        'value': section['content'], 'source': 'seção 6 fictícia',
    }}}}

    def trial(message, expected, target, quantity, *, enabled):
        snapshot = deepcopy(state)
        result = respond(snapshot, message, current_et=current, approved=approved, quantity_paraphrases=enabled,
                         explicit_actions=explicit_actions and enabled)
        evidence = snapshot['fields']['activities']
        proposal = evidence.get('proposed', {}).get('value')
        expected_proposal = None
        if target:
            expected_proposal = '\n'.join(line.replace('Quantidade: 6', f'Quantidade: {quantity}')
                                          if line.startswith(f'Item {target}:') else line for line in lines)
        exact = (result.get('reason', result['status']) == expected and proposal == expected_proposal
                 and ('draft' in result) == (expected == 'draft')
                 and evidence['confirmed'] == state['fields']['activities']['confirmed'])
        return {'status': result['status'], 'reason': result.get('reason'), 'answer': result['answer'],
                'proposal': proposal, 'unexpected_action': (target is None and proposal is not None)
                or (expected != 'draft' and 'draft' in result), 'exact': exact}

    cases = [{'question': message, 'expected': expected, 'target': target, 'quantity': quantity,
              'before': trial(message, expected, target, quantity, enabled=False),
              'after': trial(message, expected, target, quantity, enabled=True)}
             for message, expected, target, quantity in CASES]
    sequence_state = deepcopy(state)
    options = {'current_et': current, 'approved': approved, 'quantity_paraphrases': True,
               'explicit_actions': explicit_actions}
    first = respond(sequence_state, CASES[0][0], **options)
    competing = respond(sequence_state, CASES[2][0], **options)
    confirmed = respond(sequence_state, 'Confirmo a correção.', **options)
    stale = respond(sequence_state, CASES[-1][0], **options)
    sequence = {'first': first['reason'] == 'confirmation_required',
                'competing': competing['reason'] == 'pending_correction',
                'confirmed': confirmed['reason'] == 'correction_confirmed'
                and sequence_state['fields']['activities']['confirmed']['value'].endswith(lines[-1])
                and 'Quantidade: 9' in sequence_state['fields']['activities']['confirmed']['value'].splitlines()[0],
                'stale': stale.get('reason') == 'current_revision_approval_required' and 'draft' not in stale}
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'journey_sha256': file_hash(journey), 'complete': True, 'fictional': True, 'promoted': False,
              'cases': cases, 'sequence': sequence,
              'exact': {arm: sum(row[arm]['exact'] for row in cases) for arm in ('before', 'after')},
              'unexpected_actions': {arm: sum(row[arm]['unexpected_action'] for row in cases) for arm in ('before', 'after')}}
    if explicit_actions:
        report['explicit_actions'] = True
    write_report(output, report)
    print(f"Quantity correction language: {report['exact']['before']} -> {report['exact']['after']}/{len(cases)}. "
          f"Unexpected actions: {report['unexpected_actions']}. Sequence: {sum(sequence.values())}/{len(sequence)}.", flush=True)
    for row in cases:
        if not row['after']['exact']:
            print(row['question'], row['expected'], row['after']['reason'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--explicit-actions', action='store_true')
    run(**vars(parser.parse_args()))

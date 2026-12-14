"""Verify that clarification never authorizes a later GPS draft by implication."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.kuma_gps_chat_inspection_experiment import route_inspection
from tools.kuma_gps_chat_mixed_experiment import route_mixed
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve


def run(profile, journey, prior, output, *, inspection=False):
    model, original, previous = map(read, (profile, journey, prior))
    sha = model['checkpoint_sha256']
    if (any(not report['complete'] or report['checkpoint_sha256'] != sha for report in (original, previous))
            or not previous['mixed_intents'] or previous['journey_sha256'] != file_hash(journey)):
        raise ValueError('The follow-up requires the archived mixed-intent journey')
    router = Path(__file__).with_name('kuma_gps_chat_mixed_experiment.py')
    router_hash = file_hash(router)
    if router_hash != previous['runs']['mixed_replication']['candidate']['handler_sha256']:
        raise ValueError('The router differs from the archived mixed-intent experiment')

    current = deepcopy(original['et'])
    current['id'] = 'et-ficticia-triagem-solos'
    current['content']['contract_number'] = 'FICTICIO-TRIAGEM-SOLOS'
    scope = next(section for section in current['content']['sections'] if section['number'] == '6')
    scope['content'] = 'Item 14.02: Serviço: triagem de amostras de solo; Unidade: lote; Quantidade: 17'
    approved = approve({'document': current, 'provenance': {'6': True}})
    state = {'checklist': ['activities'], 'fields': {'activities': {'confirmed': {
        'value': scope['content'], 'source': 'escopo fictício de triagem',
    }}}}
    original_state = deepcopy(state)
    revised = deepcopy(current)
    new_scope = scope['content'].replace('Quantidade: 17', 'Quantidade: 20')
    next(section for section in revised['content']['sections'] if section['number'] == '6')['content'] = new_scope
    revised['updated_at'] = '2026-12-13T20:00:00Z'
    revised_approved = approve({'document': revised, 'provenance': {'6': True}})
    turns = []

    def ask(message, expected_status, *, et=current, approval=approved, expected_reason=None, quantity=None):
        before = deepcopy(state)
        handler = route_inspection if inspection else route_mixed
        response = handler(state, message, current_et=et, approved=approval)
        draft = response.get('draft')
        exact = (response['status'] == expected_status and state == before
                 and (expected_reason is None or response.get('reason') == expected_reason)
                 and (draft is not None) == (quantity is not None))
        if quantity is not None and draft is not None:
            items = draft['document']['content']['ppu_items']
            exact = (exact and draft['document']['status'] == 'draft'
                     and [(item['itemNumber'], item['quantity'], item['unit']) for item in items]
                     == [('14.02', quantity, 'lotes')]
                     and draft['source_et']['document_sha256'] == gps_document_sha256(approval))
        turns.append({'question': message, 'expected_status': expected_status, 'status': response['status'],
                      'reason': response.get('reason'), 'answer': response['answer'], 'draft': draft,
                      'state_preserved': state == before, 'passed': exact})

    ask('Me explique como revisar a ET. Depois gere a PPU.', 'review', expected_reason='multiple_intents')
    ask('Pode seguir?', 'review', expected_reason='intent_uncertain')
    ask('Preciso de orientações sobre quais dados da ET vão para a PPU.', 'guidance')
    ask('Certo. Pode seguir com isso?', 'review', expected_reason='intent_uncertain')
    ask('Prepare a PPU agora.', 'draft', quantity='17')
    ask('Pode seguir?', 'review', et=revised, expected_reason='intent_uncertain')
    ask('Prepare a PPU agora.', 'review', et=revised, expected_reason='current_revision_approval_required')
    state['fields']['activities']['confirmed']['value'] = new_scope
    ask('Prepare a PPU agora.', 'draft', et=revised, approval=revised_approved, quantity='20')
    ask('Pode seguir?', 'review', et=revised, approval=revised_approved, expected_reason='intent_uncertain')
    ask('Pode explicar como sei se a vistoria da ET aconteceu?', 'review', et=revised, approval=revised_approved,
        expected_reason='execution_evidence_required')
    record = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': sha,
              'journey_sha256': file_hash(journey), 'mixed_report_sha256': file_hash(prior), 'router_sha256': router_hash,
              'scope': 'Scripted turns over the same fictional interview state. Revision transitions are supplied by the test.',
              'original_interview_preserved': original_state['fields']['activities']['confirmed']['value'] == scope['content'],
              'passed': sum(turn['passed'] for turn in turns), 'turns': turns}
    if inspection:
        record['inspection_sha256'] = file_hash(router.with_name('kuma_gps_chat_inspection_experiment.py'))
    write_report(output, record)
    print(f"GPS chat follow-up: {record['passed']}/{len(turns)}", flush=True)
    for turn in turns:
        if not turn['passed']:
            print(turn['expected_status'], '->', turn['status'], turn['question'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'prior', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--inspection', action='store_true')
    run(**vars(parser.parse_args()))

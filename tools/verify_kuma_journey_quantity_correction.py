"""Check that a confirmed quantity reaches only the PPU of the matching approved ET."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_interview_checkpoint import load_interview_checkpoint, save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve, respond


def run(profile, journey, previous, output):
    active, original, prior = map(read, (profile, journey, previous))
    if (not original['complete'] or not prior['complete'] or prior['journey_sha256'] != file_hash(journey)
            or any(data['checkpoint_sha256'] != active['checkpoint_sha256'] for data in (original, prior))):
        raise ValueError('Expected the verified journey and correction reports')

    original_et = deepcopy(original['et'])
    target = next(row for row in original_et['content']['sections'] if row['number'] == '6')
    target['content'] += '\r\nItem 2.05: Serviço: catalogação de pastas; Unidade: lote; Quantidade: 6'
    target_original = target['content']
    state = {'checklist': ['activities'], 'fields': {'activities': {'confirmed': {
        'value': target_original, 'source': 'escopo de duas atividades fictícias',
    }}}}
    initial_state = deepcopy(state)
    old_approval = approve({'document': original_et, 'provenance': {'6': True}})
    request = 'Gere a PPU agora com a ET aprovada.'
    cases = {}

    def say(name, message, *, current=original_et, approved=old_approval, interview=state):
        result = respond(interview, message, current_et=current, approved=approved)
        cases[name] = {'user': message, 'kuma': result}
        return result

    baseline = say('original', request)
    invalid = (
        say('unknown_item', 'Corrija a quantidade do item 2.99 para 9.'),
        say('ambiguous_number', 'Corrija a quantidade do item 2.04 para 1.000.'),
    )
    same = say('same_quantity', 'Corrija a quantidade do item 2.04 para 6.')
    duplicate = deepcopy(state)
    duplicate['fields']['activities']['confirmed']['value'] += '\n' + target_original.splitlines()[0]
    duplicated = say('duplicate_item', 'Corrija a quantidade do item 2.04 para 9.', interview=duplicate)
    no_mutation = state == initial_state and 'proposed' not in duplicate['fields']['activities']
    proposed = say('proposed', 'Corrija a quantidade do item 2.04 para 9.')
    still_six = state['fields']['activities']['confirmed']['value'] == target_original
    pending = say('pending', request)
    confirmed = say('confirmed', 'Confirmo a correção.')
    old_revision = say('old_revision', request)
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'quantidade-r1.json'
        first = save_interview_checkpoint(path, initial_state, interview_id=original_et['id'], revision=1)
        updated_path = Path(directory) / 'quantidade-r2.json'
        second = save_interview_checkpoint(updated_path, state, interview_id=original_et['id'], revision=2,
                                           previous=(path, first['sha256']))
        previous_state = load_interview_checkpoint(path, interview_id=original_et['id'], revision=1,
                                                   expected_sha256=first['sha256'])
        revised = draft_et_from_interview(updated_path, interview_id=original_et['id'], revision=2,
                                          expected_sha256=second['sha256'], et_id=original_et['id'],
                                          et_updated_at='2026-12-13T19:50:00Z', include_all_sections=True,
                                          contract_number=original_et['content']['contract_number'])
    current = revised['document']
    approved = approve(revised)
    stale = say('same_timestamp_stale_quantity', request, current=current,
                approved={**old_approval, 'updated_at': current['updated_at']})
    unapproved = say('new_revision_without_approval', request, current=current, approved=current)
    accepted = say('new_revision_approved', request, current=current, approved=approved)
    repeated = say('new_revision_approved_again', request, current=current, approved=approved)
    after = accepted.get('draft', {})
    before = baseline.get('draft', {})
    before_items, after_items = ({row['itemNumber']: row for row in draft.get('document', {}).get('content', {}).get('ppu_items', [])}
                                 for draft in (before, after))
    old_item, new_item = before_items.get('2.04', {}), after_items.get('2.04', {})
    checks = {
        'invalid_and_duplicate_leave_state_unchanged': no_mutation
        and all(row.get('reason') == 'quantity_correction_unverified' for row in (*invalid, duplicated)),
        'same_quantity_needs_no_correction': same.get('reason') == 'correction_same_value',
        'proposal_preserves_six': proposed.get('reason') == 'confirmation_required' and still_six
        and all(value in proposed['answer'] for value in ('6 lotes', '9 lotes', '2.04')),
        'ppu_blocked_while_pending': pending.get('reason') == 'pending_correction' and 'draft' not in pending,
        'confirmed_interview_preserves_other_lines': confirmed.get('reason') == 'correction_confirmed'
        and state['fields']['activities']['confirmed']['value'] == target_original.replace('Quantidade: 6', 'Quantidade: 9', 1),
        'immutable_previous_interview': previous_state == initial_state and target['content'] == target_original,
        'old_approval_rejected': all(row.get('reason') == 'current_revision_approval_required' and 'draft' not in row
                                     for row in (old_revision, stale)),
        'new_revision_requires_approval': unapproved.get('reason') == 'gps_document_unapproved' and 'draft' not in unapproved,
        'only_target_quantity_changes': old_item.get('quantity') == '6' and new_item.get('quantity') == '9'
        and {key: old_item.get(key) for key in ('description', 'unit')} == {
            key: new_item.get(key) for key in ('description', 'unit')
        } and new_item.get('unit') == 'lotes' and 'item 2.04 com 9 lotes' in accepted['answer'],
        'neighbor_remains_six': after_items.get('2.05', {}).get('quantity') == '6'
        and after_items['2.05'] == before_items.get('2.05') and set(after_items) == set(before_items),
        'cites_nine_in_new_section_six': 'Quantidade: 9' in new_item.get('sourceSection6Excerpt', '')
        and after.get('source_et', {}).get('document_sha256') == gps_document_sha256(approved)
        and before.get('source_et', {}).get('document_sha256') == gps_document_sha256(old_approval),
        'retry_keeps_ppu_draft': after.get('document', {}).get('status') == 'draft' and accepted == repeated,
    }
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'journey_sha256': file_hash(journey), 'complete': all(checks.values()), 'fictional': True,
              'promoted': False, 'passed': sum(checks.values()), 'checks': checks, 'cases': cases,
              'interview_revision_sha256': [first['sha256'], second['sha256']]}
    write_report(output, report)
    print(f"Quantity correction: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)

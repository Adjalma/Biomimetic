"""Replay a fictional ET correction across interview restarts and PPU approvals."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_interview_checkpoint import load_interview_checkpoint, save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.long_training import file_hash
from tools.kuma_gps_chat_coordinated_experiment import route_coordinated
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve, respond


def run(profile, journey, previous, output):
    active, archived, reserve = map(read, (profile, journey, previous))
    checkpoint = active['checkpoint_sha256']
    handler_hash = file_hash(Path(__file__).with_name('kuma_gps_chat_coordinated_experiment.py'))
    if (any(not report['complete'] or not report['fictional'] or report['promoted']
            or report['checkpoint_sha256'] != checkpoint for report in (archived, reserve))
            or reserve['runs']['coordinated_reserve']['candidate']['handler_sha256'] != handler_hash):
        raise ValueError('Expected the archived fictional journey and coordinated request evaluation')

    initial = deepcopy(archived['et'])
    identity = 'et-ficticia-inventario-matrizes'
    contract = 'FICTICIO-INVENTARIO-MATRIZES'
    initial['id'] = identity
    initial['content']['contract_number'] = contract
    original_scope = ('Item 8.10: Serviço: inventário de matrizes; Unidade: caixa; Quantidade: 24\n'
                      'Item 8.11: Serviço: inspeção de bandejas; Unidade: lote; Quantidade: 3')
    next(row for row in initial['content']['sections'] if row['number'] == '6')['content'] = original_scope
    initial_approval = approve({'document': initial, 'provenance': {'6': True}})
    original_state = {'checklist': ['activities'], 'fields': {'activities': {'confirmed': {
        'value': original_scope, 'source': 'seção 6 da ET fictícia',
    }}}}
    state = deepcopy(original_state)
    checks = {}
    turns = {}
    request = 'Prepare a PPU agora.'

    def ask(name, message, *, current=initial, approved=initial_approval):
        before = deepcopy(state)
        response = route_coordinated(state, message, current_et=current, approved=approved)
        turns[name] = {'question': message, 'response': response, 'state_preserved': state == before}
        return response

    before = ask('first_ppu', request).get('draft')
    proposed = respond(state, 'Corrija a quantidade do item 8.10 para 28.', current_et=initial,
                       approved=initial_approval, quantity_paraphrases=True, explicit_actions=True)
    checks['proposal_requires_confirmation'] = proposed.get('reason') == 'confirmation_required'

    with TemporaryDirectory() as directory:
        root = Path(directory)

        def save(revision, snapshot, prior=None):
            path = root / f'r{revision}.json'
            saved = save_interview_checkpoint(path, snapshot, interview_id=identity, revision=revision, previous=prior)
            return path, saved['sha256']

        def load(revision, saved):
            path, sha = saved
            return load_interview_checkpoint(path, interview_id=identity, revision=revision, expected_sha256=sha)

        first = save(1, original_state)
        pending = save(2, state, first)
        state = load(2, pending)
        checks['proposal_recovered_without_overwriting_confirmed'] = (
            state['fields']['activities']['confirmed'] == original_state['fields']['activities']['confirmed']
            and 'Quantidade: 28' in state['fields']['activities']['proposed']['value'])
        checks['resumed_pending_blocks_ppu'] = ask('pending_after_reopen', request).get('reason') == 'pending_correction'
        confirmation = respond(state, 'Confirmo a correção.', current_et=initial, approved=initial_approval)
        checks['explicit_confirmation'] = confirmation.get('reason') == 'correction_confirmed'
        confirmed = save(3, state, pending)
        state = load(3, confirmed)
        checks['earlier_snapshots_preserved'] = load(1, first) == original_state and 'proposed' in load(2, pending)['fields']['activities']
        checks['old_et_blocked_after_reopen'] = ask('old_et_after_reopen', request).get('reason') == 'current_revision_approval_required'
        path, checksum = confirmed
        revision = draft_et_from_interview(path, interview_id=identity, revision=3, expected_sha256=checksum,
                                           et_id=identity, et_updated_at=initial['updated_at'], contract_number=contract,
                                           include_all_sections=True)

    current = revision['document']
    approval = approve(revision)
    checks['same_timestamp_prior_approval_blocked'] = (
        ask('stale_approval_same_timestamp', request, current=current).get('reason') == 'current_revision_approval_required')
    checks['clarifies_mixed_prompt_without_draft'] = (
        ask('combined_request', 'Pode explicar o escopo e montar a PPU com esta revisão?',
            current=current, approved=approval).get('reason') == 'multiple_intents')
    checks['vague_followup_without_draft'] = (
        ask('ambiguous_followup', 'Pode dar andamento?', current=current, approved=approval).get('reason') == 'intent_uncertain')
    after = ask('reapproved_ppu', request, current=current, approved=approval).get('draft')
    repeated = ask('reapproved_ppu_retry', request, current=current, approved=approval).get('draft')
    previous_rows, rows = (draft['document']['content']['ppu_items'] if draft else [] for draft in (before, after))
    checks['only_confirmed_quantity_and_citation_change'] = (
        len(previous_rows) == len(rows) == 2 and previous_rows[0]['quantity'] == '24'
        and rows[0] == {**previous_rows[0], 'quantity': '28', 'sourceSection6Excerpt': original_scope.splitlines()[0].replace('24', '28')}
        and previous_rows[1] == rows[1])
    checks['ppu_cites_exact_approval'] = bool(after and before and after['document']['status'] == 'draft'
                                              and before['source_et']['document_sha256'] == gps_document_sha256(initial_approval)
                                              and after['source_et']['document_sha256'] == gps_document_sha256(approval))
    checks['retry_is_identical'] = bool(after and after == repeated)
    allowed_drafts = {'first_ppu', 'reapproved_ppu', 'reapproved_ppu_retry'}
    checks['chat_preserves_interview_and_draft_boundaries'] = all(turn['state_preserved'] and
        ('draft' in turn['response']) == (name in allowed_drafts) for name, turn in turns.items())
    report = {'complete': all(checks.values()), 'fictional': True, 'promoted': False,
              'scope': 'Local research workflow with serialized interview revisions and simulated ET approvals; no model inference.',
              'checkpoint_sha256': checkpoint, 'journey_sha256': file_hash(journey), 'previous_sha256': file_hash(previous),
              'handler_sha256': handler_hash, 'checks': checks, 'passed': sum(checks.values()), 'turns': turns,
              'interview_revision_sha256': [item[1] for item in (first, pending, confirmed)]}
    write_report(output, report)
    print(f"Resumed ET revision: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)

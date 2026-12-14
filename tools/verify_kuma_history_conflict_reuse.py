"""Retest that a proposal matching history never replaces a current confirmed ET value."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import torch

from kuma_native.gps_interview import next_interview_question
from kuma_native.gps_interview_checkpoint import load_interview_checkpoint, save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_history_header_experiment import select_history_by_header
from tools.kuma_gps_interview_writer import write_unified_interviews
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_history_header_selection import LABELS, table


def run(profile, previous, output):
    active, prior = map(read, (profile, previous))
    sha = active['checkpoint_sha256']
    if (not prior['complete'] or not prior['fictional'] or prior['promoted'] or prior['checkpoint_sha256'] != sha
            or not all(prior['checks'].values())):
        raise ValueError('Expected the checked history-to-draft workflow')
    demand, revision = 'FICT-REVISAO-SC-58', 'RV-05'
    historical, current = 'Pavilhão Cobre', 'Oficina Peroba'
    document = '\n'.join(table((4, 2, 1, 3, 0), (
        (demand, 'histórico', revision, 'local de execução', historical),
        ('FICT-OUTRA-58', 'histórico', revision, 'local de execução', 'Sala Rio'),
    ), LABELS))
    selected = select_history_by_header(document, 'serviceLocation', demand, revision)['action']['historical']
    proposed = {'value': historical, 'source': 'proposta atual de reaproveitar o local anterior', 'revision': 'P-02'}
    confirmed = {'value': current, 'source': 'ata atual de confirmação do local', 'revision': 'A-03'}
    state = {'checklist': ['serviceLocation', 'serviceDuration'],
             'fields': {'serviceLocation': {'historical': selected, 'confirmed': confirmed},
                        'serviceDuration': {'confirmed': {'value': '16 dias úteis após ordem de serviço', 'source': 'ata atual'}}}}
    conflict = deepcopy(state)
    conflict['fields']['serviceLocation']['proposed'] = proposed
    resolved = deepcopy(conflict)
    resolved['fields']['serviceLocation'].pop('proposed')
    resolved['fields']['serviceLocation']['confirmed'] = {**confirmed, 'source': 'ata fictícia de resolução da divergência'}
    ask = next_interview_question(conflict['fields'], conflict['checklist'])['action']
    runtime = UnifiedKuma.from_profile(profile, active)
    written, = write_unified_interviews(runtime, [(ask, {'family': 'revisão de local para manutenção fictícia'})], sha)
    drafts, links = [], []
    with TemporaryDirectory() as folder:
        root = Path(folder)
        parent = None
        for index, version in enumerate((state, conflict, resolved), 1):
            path = root / f'checkpoint-{index}.json'
            saved = save_interview_checkpoint(path, version, interview_id=demand, revision=index, previous=parent)
            parent = (path, saved['sha256'])
            links.append(saved)
            drafts.append(draft_et_from_interview(path, interview_id=demand, revision=index, expected_sha256=saved['sha256'],
                                                  et_id='et-' + demand, et_updated_at=f'2026-12-13T20:1{index}:00Z',
                                                  contract_number=demand, include_all_sections=True))
        restored = load_interview_checkpoint(root / 'checkpoint-1.json', interview_id=demand, revision=1,
                                             expected_sha256=links[0]['sha256'])
    before, blocked, after = [{row['number']: row for row in draft['document']['content']['sections']} for draft in drafts]
    checks = {
        'correct_historical_source': selected['value'] == historical and selected['revision'] == revision,
        'proposal_is_not_confirmation': conflict['fields']['serviceLocation']['confirmed'] == confirmed,
        'question_describes_both_roles': all(value in written['question'] for value in (current, historical))
        and written['action'] == 'resolve_conflict' and written['confirmed'] == confirmed and written['proposal'] == proposed,
        'historical_trace_preserved': written['historical'] == selected,
        'learned_writer_used': written['writing'] == 'verified_learned_writer',
        'conflict_has_priority': ask['field'] == 'serviceLocation' and ask['action'] == 'resolve_conflict',
        'conflicted_section_pending': blocked['5']['status'] == 'pending' and not blocked['5']['content']
        and any(row['section'] == '5' and row['reason'] == 'resolve_conflict' for row in drafts[1]['pending']),
        'other_confirmed_section_preserved': before['9'] == blocked['9'] == after['9'],
        'only_resolved_value_enters_draft': before['5'] == after['5'] and current in after['5']['content']
        and historical not in repr(drafts),
        'resolution_attributed': drafts[2]['provenance']['5']['confirmed'] == resolved['fields']['serviceLocation']['confirmed'],
        'first_revision_intact': restored == state,
        'linked_revisions': all(new['previous_sha256'] == old['sha256'] for old, new in zip(links, links[1:])),
    }
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'scope': 'Fictional export, explicit current proposal and scripted resolution.',
              'passed': sum(checks.values()), 'checks': checks, 'written': written, 'drafts': drafts, 'checkpoints': links}
    write_report(output, report)
    print(f"Conflicting historical reuse: {report['passed']}/{len(checks)}", flush=True)
    if not all(checks.values()):
        print([key for key, passed in checks.items() if not passed], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

"""Validate historical source selection and writing on new fictional exports."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.gps_interview import FIELDS
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_history_header_experiment import select_history_by_header
from tools.kuma_gps_history_source_experiment import select_history
from tools.kuma_gps_interview_writer import write_unified_interviews
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_history_source_selection import raw_line


VALUES = (
    ('serviceLocation', 'Sala Feldspato', 'Sala Turmalina'),
    ('serviceDuration', '37 dias corridos', '15 dias úteis'),
    ('sapContractNumber', '00008429-R', '00004829-R'),
    ('measurement', 'ficha de conferência I-37', 'ficha de conferência I-73'),
    ('references', 'ATA-RC-77 rev. C', 'ATA-CR-77 rev. B'),
    ('familyCode', '0032.10-B', '0032.01-B'),
)


def run(profile, previous, output):
    active, archive = read(profile), read(previous)
    sha = active['checkpoint_sha256']
    tool = Path(__file__).with_name('kuma_gps_history_header_experiment.py')
    if (not archive['complete'] or not archive['fictional'] or archive['promoted']
            or archive['checkpoint_sha256'] != sha or archive['tool_sha256'] != file_hash(tool)):
        raise ValueError('Expected the archived verified historical writing report')
    rows = []
    jobs = []
    def add(label, field, demand, revision, lines, expected_action, expected_value=None, expected_reason=None):
        document = '\n'.join(lines)
        row = {'id': label, 'field': field, 'demand': demand, 'revision': revision, 'document': document,
               'expected_action': expected_action, 'expected_value': expected_value, 'expected_reason': expected_reason}
        for arm, select in (('baseline', select_history), ('header', select_history_by_header)):
            result = select(document, field, demand, revision)
            action = result.get('action', {})
            citation = action.get('historical', {})
            passed = (action.get('action') == expected_action and citation.get('value') == expected_value
                      and result.get('reason') == expected_reason)
            if expected_value is not None:
                passed = (passed and citation.get('quote') in lines and citation.get('demand') == demand
                          and citation.get('revision') == revision)
            row[arm] = {'passed': passed, 'result': result}
        if row['header']['passed'] and expected_action == 'confirm_historical_reference':
            jobs.append((row, row['header']['result']['action']))
        rows.append(row)

    for index, (field, value, alternative) in enumerate(VALUES, 1):
        demand, revision = f'FICTICIO-REVISAO-{index:02d}', 'R-041'
        label = FIELDS[field][0]
        table = ['| Valor | Campo | Revisão | Origem | Demanda |', '| --- | --- | --- | --- | --- |',
                 f'| {alternative} | {label} | {revision} | histórica | FICTICIO-OUTRA-{index:02d} |',
                 f'| {alternative} | {label} | R-040 | histórica | {demand} |',
                 f'| {value} | {label} | {revision} | histórica encerrada | {demand} |',
                 f'| {alternative} | {label} | {revision} | minuta | {demand} |']
        fake = raw_line(demand, 'histórico', revision, field, alternative, table=False)
        add(f'competing-{index}', field, demand, revision, table + ['', '```', fake, '```'],
            'confirm_historical_reference', value)
    field, value, alternative = VALUES[0]
    demand, revision = 'FICTICIO-CONTROLE-101', 'R-044'
    valid = raw_line(demand, 'histórico', revision, field, value, table=False)
    other = raw_line(demand, 'histórico', revision, field, alternative, table=False)
    add('same_revision_conflict', field, demand, revision, [valid, other], None, expected_reason='ambiguous_source')
    add('other_revision_only', field, demand, revision,
        [raw_line(demand, 'histórico', 'R-043', field, alternative, table=False)], 'request_missing',
        expected_reason='no_matching_source')
    runtime = UnifiedKuma.from_profile(profile, active)
    written = write_unified_interviews(runtime, [(action, {'family': 'controle de revisões fictícias'}) for _, action in jobs],
                                       sha, normalize_history=True)
    for (row, action), result in zip(jobs, written, strict=True):
        evidence = action['historical']
        row['writing'] = result
        row['writing_preserved'] = (result['historical'] == evidence and evidence['value'] in result['question']
                                    and 'confirmed' not in result and result['writing'] == 'verified_learned_writer')
    scores = {arm: sum(row[arm]['passed'] for row in rows) for arm in ('baseline', 'header')}
    scores['writing'] = sum(row['writing_preserved'] for row, _ in jobs)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': sha,
                          'source_sha256': file_hash(previous), 'tool_sha256': file_hash(tool), 'cases': rows, 'scores': scores})
    print(scores, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

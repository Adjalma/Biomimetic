"""Measure retention when skipping a drafting stage on the archived 32-case reserve."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_quantity_branching import measure
from tools.train_procedure_staircase import write_report
from tools.train_quantity_language_diversity import Case
from tools.validate_kuma_unified import read


def run(profile, fixtures, previous, output):
    active, archived = map(read, (profile, previous))
    if archived['cases_sha256'] != file_hash(fixtures):
        raise ValueError('The input cases differ from the archived reserve')
    cases = [Case(**{key: value for key, value in row.items() if key != 'form'}) for row in read(fixtures)]
    runtime = UnifiedKuma.from_profile(profile, active)
    prior = runtime.write_quantities(cases, measure)
    if prior != {key: archived[key] for key in prior}:
        raise ValueError('The active checkpoint did not reproduce the archived results')
    key = 'reptile-4'
    remaining = [case for case in cases if prior['attempts']['reference'][case.values['I']]['accepted'] is None]
    alternative = runtime.evaluate_writer(remaining, measure, writer=runtime.quantity_writers['reptile-13'])
    proposed = {**prior['attempts']['reference'], **alternative}
    if proposed.keys() != prior['final'].keys():
        raise ValueError('The two configurations must address the same cases')
    removed_stage_cases = {item for item, row in prior['attempts'][key].items() if row['accepted'] is not None}
    changed = {item: {'current': row['accepted'], 'without_stage_4': proposed[item]['accepted']}
               for item, row in prior['final'].items() if row['accepted'] != proposed[item]['accepted']}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'scope': 'Archived quantity reserve replay and an in-memory skip of Reptile stage 4.',
              'fixture_sha256': file_hash(fixtures), 'previous_sha256': file_hash(previous),
              'benchmark_sha256': file_hash(Path(__file__)), 'cases': len(cases),
              'current': sum(row['accepted'] is not None for row in prior['final'].values()),
              'without_stage_4': sum(row['accepted'] is not None for row in proposed.values()),
              'stage_4_recoveries': sorted(removed_stage_cases), 'changed_responses': changed,
              'changed_to_refusal': sum(row['without_stage_4'] is None for row in changed.values()),
              'alternative_stage_13_attempts': alternative}
    write_report(output, report)
    print({key: report[key] for key in ('cases', 'current', 'without_stage_4', 'changed_to_refusal', 'changed_responses')},
          flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'fixtures', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

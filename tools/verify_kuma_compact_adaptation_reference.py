"""Compare adapted projections to the frozen active writer on their exact queries."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import exact
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(profile, previous, output):
    active, prior = read(profile), read(previous)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified compact adaptation experiment')
    queries = [Case(**row) for task in prior['tasks'] for row in task['query']]
    controls = [Case(**row) for row in prior['controls']]
    if len(queries) != 8 or len(controls) != 4 or len({row.key for row in queries + controls}) != 12:
        raise ValueError('Unexpected query or control partition')
    runtime = UnifiedKuma.from_profile(profile, active)
    direct = runtime.write(queries + controls, evaluate, NAMES)['answers']
    normalized_rows = [normalize_historical_case(row) for row in queries]
    normalized = runtime.evaluate_writer(normalized_rows, evaluate)
    variants = {method: {row['key']: row for task in prior['tasks'] for row in task['methods'][method]['query']}
                for method in ('sequential', 'reptile')}
    records = []
    for case in queries:
        outcomes = {'active_direct': direct[case.key], 'active_normalized': normalized[case.key]}
        for method, variants_by_key in variants.items():
            row = variants_by_key[case.key]
            for stage in ('before', 'after'):
                outcomes[f'{method}_{stage}'] = row[stage]
                if exact(case, row[stage]) != row[f'{stage}_exact']:
                    raise ValueError('An archived outcome is inconsistent with the exact-evidence check')
        records.append({'key': case.key, 'family': case.family, 'values': case.values,
                        'outcomes': outcomes, 'exact': {name: exact(case, row) for name, row in outcomes.items()}})
    counts = {name: sum(row['exact'][name] for row in records) for name in records[0]['exact']}
    retention = {}
    for name in ('sequential', 'reptile'):
        deviations = [key for task in prior['tasks'] for key, pair in task['methods'][name]['control_answers'].items()
                      if pair['after']['answer'] != direct[key]['answer']]
        adaptation_changes = sum(len(task['methods'][name]['controls_changed']) for task in prior['tasks'])
        retention[name] = {'evaluations': len(controls) * len(prior['tasks']), 'different_from_active': len(deviations),
                           'unique_controls_different_from_active': len(set(deviations)),
                           'changed_during_adaptation': adaptation_changes}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'cases': records, 'counts': counts, 'controls': retention,
              'reptile_gains_also_normalized': sum(row['exact']['reptile_after'] and not row['exact']['reptile_before']
                                                   and row['exact']['active_normalized'] for row in records)}
    write_report(output, report)
    print(counts, retention, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

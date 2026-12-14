"""Replay newly drafted answers from a paired Kaggle round using its saved projections."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(profile, archive, output):
    active, recorded = map(read, (profile, archive))
    reconstruction = read(archive.with_name('reconstruction.json'))
    case_path = archive.with_name('cases.json')
    fixtures = read(case_path)
    if (recorded['status'] != 'complete' or recorded['checkpoint_sha256'] != reconstruction['reconstructed_sha256']
            or reconstruction['active_source_sha256'] != active['checkpoint_sha256']):
        raise ValueError('The archived Kaggle reconstruction does not match the active model')
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, recorded['band'][1] - recorded['band'][0])
    if [start, stop] != recorded['band']:
        raise ValueError('Projection geometry differs from the archived Kaggle round')
    weights = {}
    for method, old in recorded['arms'].items():
        path = archive.with_name(f'{method}.pt')
        if old['weights_sha256'] != file_hash(path):
            raise ValueError(f'Weights differ for {method}')
        weights[method] = torch.load(path, map_location='cpu', weights_only=True)
        if weights[method].shape != columns.shape or not torch.isfinite(weights[method]).all():
            raise ValueError(f'Invalid archived projection for {method}')
    checked = {}
    for split in ('calibration', 'held', 'controls'):
        cases = [Case(**row) for row in fixtures[split]]
        baseline = runtime.write(cases, evaluate, NAMES)['answers']
        archived = recorded['baseline'][split]['answers']
        baseline_diffs = [key for key in archived if baseline[key]['answer'] != archived[key]['answer']]
        pending = [case for case in cases if baseline[case.key]['answer'] is None]
        arms = {}
        for method, tensor in weights.items():
            made = evaluate_projection(runtime, pending, columns, tensor) if pending else {}
            final = baseline | {key: row for key, row in made.items() if row['answer'] is not None}
            changes = recorded['arms'][method][split]['changes']
            targets = archived | {key: row['measured'] for key, row in changes.items()}
            diffs = {key: {'expected': targets[key]['answer'], 'actual': final[key]['answer']}
                     for key in targets if final[key]['answer'] != targets[key]['answer']}
            arms[method] = {'correct': sum(row['answer'] is not None for row in final.values()), 'different': diffs,
                            'retried': {key: value for key, value in made.items()}}
        checked[split] = {'cases': len(cases), 'baseline_correct': sum(row['answer'] is not None for row in baseline.values()),
                          'baseline_differences': baseline_diffs, 'pending': len(pending), 'methods': arms}
        print(split, len(cases), len(pending), len(baseline_diffs),
              {key: (arm['correct'], len(arm['different'])) for key, arm in arms.items()}, flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('Temporary learned projection was not cleared')
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False, 'in_memory': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(archive),
                          'cases_sha256': file_hash(case_path), 'band': recorded['band'],
                          'weights': {key: row['weights_sha256'] for key, row in recorded['arms'].items()}, 'checks': checked})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

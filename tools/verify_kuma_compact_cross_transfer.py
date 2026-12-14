"""Measure whether a saved local adaptation transfers to the other held family."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import exact
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(profile, archive, source, output):
    active, prior = read(profile), read(source)
    study_path = source.with_name('report.json')
    study, gpu = read(study_path), read(archive / 'report.json')
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or not study['complete'] or not study['fictional'] or study['promoted']
            or any(row['checkpoint_sha256'] != active['checkpoint_sha256'] for row in (prior, study))
            or prior['source_sha256'] != file_hash(study_path)
            or study['gpu_sha256'] != file_hash(archive / 'report.json') or len(study['tasks']) != 2):
        raise ValueError('Expected the verified adaptation and frozen-model comparison')
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, 512)
    if [start, stop] != gpu['band']:
        raise ValueError('Unexpected candidate projection geometry')
    controls = [Case(**row) for row in study['controls']]
    report = {'complete': False, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'adaptation_sha256': file_hash(study_path), 'pairs': []}
    for index, training in enumerate(study['tasks'], 1):
        testing = study['tasks'][2 - index]
        query = [Case(**row) for row in testing['query']]
        if training['family'] == testing['family'] or {row.prompt for row in query} & {row['prompt'] for row in training['support']}:
            raise ValueError('Cross-family queries must be distinct from support')
        pair = {'support_family': training['family'], 'query_family': testing['family'], 'methods': {}}
        for method in ('sequential', 'reptile'):
            name = f'familia-{index}-{method}.pt'
            path = study_path.with_name(name)
            if file_hash(path) != study['weights'][name]:
                raise ValueError(f'Unexpected adapted projection {name}')
            weight = torch.load(path, map_location='cpu', weights_only=True)
            if weight.shape != columns.shape or not torch.isfinite(weight).all():
                raise ValueError(f'Invalid adapted tensor {name}')
            outputs = evaluate_projection(runtime, query + controls, columns, weight)
            archived = {row['key']: row for row in testing['methods'][method]['query']}
            cases = []
            for case in query:
                baseline = archived[case.key]
                result = outputs[case.key]
                cases.append({'key': case.key, 'before_exact': baseline['before_exact'],
                              'same_family_exact': baseline['after_exact'], 'cross_exact': exact(case, result),
                              'before': baseline['before'], 'cross': result})
            known = testing['methods'][method]['control_answers']
            deviations = [row.key for row in controls if outputs[row.key]['answer'] != known[row.key]['before']['answer']]
            pair['methods'][method] = {'before': sum(row['before_exact'] for row in cases),
                                       'after': sum(row['cross_exact'] for row in cases),
                                       'gained': sum(not row['before_exact'] and row['cross_exact'] for row in cases),
                                       'lost': sum(row['before_exact'] and not row['cross_exact'] for row in cases),
                                       'controls_changed': deviations, 'cases': cases}
        report['pairs'].append(pair)
        write_report(output, report)
        print(pair['support_family'], '->', pair['query_family'],
              {name: (arm['before'], arm['after'], arm['gained'], arm['lost'], len(arm['controls_changed']))
               for name, arm in pair['methods'].items()}, flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('The cross-family projection was not restored')
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

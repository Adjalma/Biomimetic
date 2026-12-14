"""Retest archived adapted projections after swapping their support families."""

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


def run(profile, source, output):
    active, previous = read(profile), read(source)
    if (not previous['complete'] or previous['promoted'] or not previous['fictional']
            or previous['checkpoint_sha256'] != active['checkpoint_sha256'] or len(previous['held']) != 2):
        raise ValueError('Expected the completed matched architecture experiment')
    runtime = UnifiedKuma.from_profile(profile, active)
    _, _, columns = add_candidate(runtime, previous['selected_width'])
    controls = [Case(**row) for row in previous['controls']]
    report = {'complete': False, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source), 'pairs': []}
    for index, supported in enumerate(previous['held'], 1):
        counterpart = previous['held'][2 - index]
        query = [Case(**row) for row in counterpart['query']]
        if supported['family'] == counterpart['family'] or {row.prompt for row in query}.intersection(
                row['prompt'] for row in supported['support']):
            raise ValueError('Cross-family queries overlap with support')
        pair = {'support_family': supported['family'], 'query_family': counterpart['family'], 'methods': {}}
        for method, archived in counterpart['methods'].items():
            name = f'familia-{index}-{method}-adaptado.pt'
            path = source.with_name(name)
            if file_hash(path) != previous['weights'][name]:
                raise ValueError(f'Unexpected saved projection: {name}')
            weights = torch.load(path, map_location='cpu', weights_only=True)
            if weights.shape != columns.shape or not torch.isfinite(weights).all():
                raise ValueError(f'Invalid saved projection: {name}')
            responses = evaluate_projection(runtime, query + controls, columns, weights)
            cases = [{'key': row.key, 'response': responses[row.key], 'exact': exact(row, responses[row.key])}
                     for row in query]
            changed = [row.key for row in controls if responses[row.key]['answer']
                       != previous['v3']['control_answers'][row.key]['answer']]
            pair['methods'][method] = {'before': archived['before'], 'same_family': archived['after'],
                                       'cross_family': sum(row['exact'] for row in cases), 'cases': cases,
                                       'changed_controls': changed}
        report['pairs'].append(pair)
        write_report(output, report)
        print(pair['support_family'], '->', pair['query_family'],
              {name: (row['before'], row['same_family'], row['cross_family'], len(row['changed_controls']))
               for name, row in pair['methods'].items()}, flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('Experimental projection was not cleared')
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

"""Retest saved format-adapted projections as a retry of the active writer."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import exact
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(profile, geometry, first, replication, output):
    active, origin = read(profile), read(geometry)
    sources = {'first': first, 'replication': replication}
    prior = {name: read(path) for name, path in sources.items()}
    sha = active['checkpoint_sha256']
    if (any(not result['complete'] or not result['fictional'] or result['promoted']
            or result['checkpoint_sha256'] != sha or result['source_sha256'] != file_hash(geometry)
            or result['width'] != origin['selected_width'] for result in prior.values())
            or set(prior['first']['families']) & set(prior['replication']['families'])):
        raise ValueError('Expected independent families with the same adaptation conditions')
    runtime = UnifiedKuma.from_profile(profile, active)
    _, _, columns = add_candidate(runtime, origin['selected_width'])
    controls = [Case(**row) for row in origin['controls']]
    queries = [Case(**row) for result in prior.values() for row in result['held']]
    if len({row.prompt for row in queries}) != len(queries):
        raise ValueError('The assessment contains duplicate query prompts')
    baseline = runtime.write(queries + controls, evaluate, NAMES)['answers']
    pending = [row for row in queries if baseline[row.key]['answer'] is None]
    reformulated = runtime.write([normalize_historical_case(row) for row in pending], evaluate, NAMES)['answers']
    report = {'complete': False, 'promoted': False, 'fictional': True, 'checkpoint_sha256': sha,
              'source_sha256': {name: file_hash(path) for name, path in sources.items()},
              'geometry_sha256': file_hash(geometry), 'v3': sum(exact(row, baseline[row.key]) for row in queries),
              'cases': len(queries), 'controls': len(controls), 'pending': len(pending), 'methods': {}}
    report['v3_reformulated'] = report['v3'] + sum(exact(row, reformulated[row.key]) for row in pending)
    for method in ('sequential', 'reptile'):
        report['methods'][method] = {}
        for mode in ('original_formats', 'mixed_formats'):
            filename = f'{method}-{mode}.pt'
            path = first.with_name(filename)
            digest = file_hash(path)
            if digest != prior['first']['weights'][filename]:
                raise ValueError(f'Unexpected saved projection {filename}')
            weights = torch.load(path, map_location='cpu', weights_only=True)
            repeated_path = replication.with_name(filename)
            if (file_hash(repeated_path) != prior['replication']['weights'][filename] or weights.shape != columns.shape
                    or not torch.isfinite(weights).all()
                    or not torch.equal(weights, torch.load(repeated_path, map_location='cpu', weights_only=True))):
                raise ValueError('The two distinct reserves must use identical adapted weights')
            responses = evaluate_projection(runtime, pending + controls, columns, weights)
            recovered = [row.key for row in pending if exact(row, responses[row.key])]
            changed = [row.key for row in controls if responses[row.key]['answer'] != baseline[row.key]['answer']]
            report['methods'][method][mode] = {
                'correct': report['v3'] + len(recovered), 'recovered': recovered, 'changed_controls': changed,
                'weights_sha256': digest, 'outputs': {row.key: responses[row.key] for row in pending},
            }
            print(method, mode, 'recovered', len(recovered), 'changed controls', len(changed), flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('The experimental weights were not cleared')
    report['complete'] = True
    write_report(output, report)
    print('Active v3:', report['v3'], 'after reformulation:', report['v3_reformulated'], '/', len(queries), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'geometry', 'first', 'replication', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

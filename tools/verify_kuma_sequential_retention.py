"""Swap the installed projection in memory and compare broader retention checks."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_quantity_branching import measure
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_procedure_staircase import write_report
from tools.train_quantity_language_diversity import Case as QuantityCase
from tools.validate_kuma_unified import compare, conversation, read


def retention(runtime, fixtures):
    outputs = {'conversation': conversation(runtime, fixtures)}
    quantity = fixtures / 'quantidades-transferencia-nova'
    rows = [QuantityCase(**{key: value for key, value in row.items() if key != 'form'})
            for row in read(quantity / 'cases.json')]
    outputs['quantities'] = runtime.write_quantities(rows, measure)
    sources = {'incorporated': ('correcao', 'reserved', 'incorporated'),
               'conflict': ('conflitos', 'reserved', 'conflict'),
               'interview': ('entrevistas', 'new_conflicts', 'conflict')}
    grouped = {}
    for name, (directory, partition, group) in sources.items():
        source = fixtures / f'kuma-500m-{directory}'
        data = read(source / 'cases.json')
        target = [Case(**row) for row in data[partition] if NAMES[row['group']] == group]
        protected = [Case(**row) for row in data.get('protected', [])] if name == 'incorporated' else []
        grouped[name] = {'protected': protected, 'corrected': target}
        written = runtime.write(protected + target, evaluate, NAMES)
        outputs[name] = {key: written['answers'] for key in ('protected', 'corrected')}
        print(name, len(protected), len(target), flush=True)
    return outputs, grouped


def run(profile, fixtures, projection_path, output):
    active, lineage = map(read, (profile, projection_path))
    details = lineage['installed_projection']
    if (not lineage['complete'] or lineage['checkpoint_sha256'] != active['checkpoint_sha256']
            or details['method'] != 'reptile' or not details['matches_active']['reptile']):
        raise ValueError('Expected verified Reptile projection in the active release')
    sequential = details['archived_weights']['sequential']
    path = Path(sequential['path'])
    if not path.is_file():
        path = projection_path.parent.parent / 'kaggle-382236607/kuma-unificada/casos-dificeis/sequential.pt'
    if file_hash(path) != sequential['sha256']:
        raise ValueError('Sequential projection differs from the Kaggle archive')
    candidate = torch.load(path, weights_only=True, map_location='cpu')
    runtime = UnifiedKuma.from_profile(profile, active)
    band = runtime.metadata['learned_band']['role']
    (layer, (start, stop)), = runtime.model.bands[band].items()
    region = runtime.model.blocks[layer].down.weight[:, start:stop]
    if candidate.shape != region.shape or not torch.isfinite(candidate).all() or torch.equal(region, candidate):
        raise ValueError('Expected a distinct, compatible sequential projection')
    saved = region.detach().clone()
    expected, grouped = retention(runtime, fixtures)
    try:
        with torch.no_grad():
            region.copy_(candidate)
        actual, _ = retention(runtime, fixtures)
    finally:
        with torch.no_grad():
            region.copy_(saved)
    checks = {}
    for name in ('conversation', 'quantities'):
        key = 'final' if name == 'quantities' else None
        old = expected[name][key] if key else expected[name]
        new = actual[name][key] if key else actual[name]
        changes = {label: {'reptile': row, 'sequential': new[label]} for label, row in old.items() if row != new[label]}
        checks[name] = {'cases': len(old), 'changes': changes}
    for name, partitions in grouped.items():
        for split, rows in partitions.items():
            if rows:
                checks[f'{name}_{split}'] = compare(expected[name][split], actual[name][split], rows)
    checkpoint = profile.parent / active['local_path']
    if active['checkpoint_sha256'] != file_hash(checkpoint) or not torch.equal(region, saved):
        raise ValueError('The retained checkpoint or restored projection differs')
    report = {'complete': True, 'promoted': False, 'in_memory': True, 'restored': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'projection_report_sha256': file_hash(projection_path),
              'sequential_sha256': sequential['sha256'], 'same': sum(row['cases'] - len(row['changes']) for row in checks.values()),
              'cases': sum(row['cases'] for row in checks.values()), 'checks': checks}
    write_report(output, report)
    print({key: (row['cases'], len(row['changes'])) for key, row in checks.items()}, flush=True)
    print(report['same'], report['cases'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'fixtures', 'projection_path', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

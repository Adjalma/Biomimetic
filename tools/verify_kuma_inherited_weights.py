"""Check the actual inherited tensors in the active unified Kuma checkpoint."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from tools.merge_kuma_learned_band import preserved
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def load(manifest):
    path = Path(manifest['local_path'])
    if file_hash(path) != manifest['checkpoint_sha256']:
        raise ValueError(f'Unexpected checkpoint digest: {path}')
    return torch.load(path, map_location='cpu', weights_only=True, mmap=True)


def run(profile, output, *, kaggle_runs=None):
    active = read(profile)
    archived = read(Path(active['archived_base']))
    previous = read(Path(active['previous_active_manifest']))
    base, parent, current = map(load, (archived, previous, active))
    original = base['weights']
    previous_weights = parent['weights']
    weights = current['weights']
    metadata = current['metadata']
    width = metadata['inherited_width']
    prior_layers = (base['identity']['model'] if base.get('long_format') == 1 else base['config'])
    if (set(original) != set(weights) or set(weights) != set(previous_weights)
            or prior_layers['hidden'] != width or parent['config'] != current['config']
            or metadata['lineage']['base_sha256'] != archived['checkpoint_sha256']
            or metadata['assembled_from'] != previous['checkpoint_sha256']):
        raise ValueError('Inherited checkpoint metadata or keys differ')
    index, (start, stop) = next(iter(metadata['bands']['continued'].items()))
    projection = f'blocks.{index}.down.weight'
    inherited, differences = {}, []
    for name, tensor in original.items():
        descendant = weights[name]
        if name.endswith(('gate.weight', 'up.weight')):
            descendant = descendant[:width]
        elif name.endswith('down.weight'):
            descendant = descendant[:, :width]
        inherited[name] = torch.equal(tensor, descendant)
        prior = previous_weights[name]
        if name == projection:
            if not (torch.equal(prior[:, :start], weights[name][:, :start])
                    and torch.equal(prior[:, stop:], weights[name][:, stop:])):
                raise ValueError('Protected columns changed outside the promoted projection')
        if not torch.equal(prior, weights[name]):
            differences.append(name)
    modules = {name: preserved(parent['metadata'][name], metadata[name])
               for name in ('writer', 'quantities', 'technical_draft', 'chat', 'adapters')}
    if not all(inherited.values()) or differences != [projection] or not all(modules.values()) or start < width:
        raise ValueError('Inherited weights or protected modules changed')
    counts = {'archive': sum(weight.numel() for weight in original.values()),
              'active': sum(weight.numel() for weight in weights.values()),
              'trained_projection': weights[projection].shape[0] * (stop - start)}
    if (counts['archive'] != archived['verified_parameter_count'] or counts['active'] != active['active_base_parameters']):
        raise ValueError('Backbone parameter counts differ from the manifests')
    report = {'complete': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'archived_sha256': archived['checkpoint_sha256'], 'previous_sha256': previous['checkpoint_sha256'],
              'parameters': counts, 'inherited_width': width, 'inherited': inherited,
              'inherited_exact': sum(inherited.values()), 'modified_tensor': projection,
              'modified_columns': [start, stop], 'modules_preserved': modules}
    if kaggle_runs is not None:
        runs = read(kaggle_runs)
        record = runs['second_round']
        kaggle_report = Path(record['local_report'])
        local = read(Path(active['learned_band_report']))
        gpu = read(kaggle_report)
        learned = metadata['learned_band']
        if (record['version'] != active['latest_kaggle_version'] or local['artifact']['sha256'] != active['checkpoint_sha256']
                or not local['retention_gate'] or gpu['status'] != 'complete' or not gpu['test']['positive_transfer']
                or learned['method'] != local['winner'] or learned['method'] != gpu['test']['method']
                or (source_digest := file_hash(kaggle_report)) != local['gpu_report_sha256']
                or source_digest != learned['source_report']):
            raise ValueError('The selected projection does not match the Kaggle promotion report')
        matches, sources = {}, {}
        selected_columns = weights[projection][:, start:stop]
        for method, arm in gpu['arms'].items():
            path = kaggle_report.with_name(f'{method}.pt')
            digest = file_hash(path)
            if digest != arm['weights_sha256'] or digest != local['arms'][method]['weights_sha256']:
                raise ValueError(f'Unexpected archived weights for {method}')
            value = torch.load(path, map_location='cpu', weights_only=True)
            if value.shape != selected_columns.shape or value.dtype != selected_columns.dtype:
                raise ValueError(f'Incompatible archived weights for {method}')
            matches[method] = torch.equal(value, selected_columns)
            sources[method] = {'path': str(path), 'sha256': digest}
        if {name for name, same in matches.items() if same} != {learned['method']} or (
            sources[learned['method']]['sha256'] != learned['weights_sha256']
        ):
            raise ValueError('The active projection does not exactly match the selected archived weights')
        report['installed_projection'] = {
            'kaggle_version': record['version'], 'report_sha256': source_digest, 'method': learned['method'],
            'matches_active': matches, 'archived_weights': sources,
            'changed_from_parent': int(torch.count_nonzero(selected_columns != previous_weights[projection][:, start:stop])),
        }
    write_report(output, report)
    print(f"Inherited tensors: {report['inherited_exact']}/{len(inherited)}. Modified: {projection}, {start}:{stop}.", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--kaggle-runs', type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

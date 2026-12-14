"""Validate and install a learned FFN band in the active unified Kuma."""

import argparse
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.build_kuma_unified import save_checkpoint
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import compare, read


def assess(reference, measured, rows):
    result = compare(reference, measured, rows)
    result['regressions'] = {
        key: item for key, item in result['changes'].items() if item['expected']['answer'] is not None
    }
    return result


def merged(profile, archive, output):
    active = read(profile)
    runtime = UnifiedKuma.from_profile(profile, active)
    source_report = archive / 'report.json'
    report = read(source_report)
    test = report['test']
    winner = test['method']
    if report['status'] != 'complete' or not test['positive_transfer'] or winner not in ('reptile', 'sequential'):
        raise ValueError('The Kaggle run requires an accepted candidate')
    if report['parent_sha256'] != 'f5f267b4d1c4976e5cbfe753bd2df23afae10089823d60ff26d4e099189c7a37':
        raise ValueError('The Kaggle run did not start from the verified unified lineage')
    fixtures = read(archive / 'cases.json')
    calibration, held, protected = ([Case(**row) for row in fixtures[split]]
                                    for split in ('calibration', 'held', 'protected'))
    training = {item['prompt'] for split in ('train', 'replay') for item in fixtures[split]}
    evaluation = {row.prompt for row in calibration + held + protected}
    if training & evaluation or len({row.key for row in calibration + held + protected}) != len(calibration + held + protected):
        raise ValueError('Training/evaluation overlap or duplicate case keys in the GPU archive')
    if {item['family'] for item in fixtures['train']} & {row.family for row in held}:
        raise ValueError('Training and held-out service families overlap')
    widths = {data['trainable_parameters'] // runtime.model.cfg.width for data in report['arms'].values()}
    width, = widths
    model = runtime.model
    index = len(model.blocks) - 1
    start = max(stop for band in model.bands.values() for _, stop in band.values())
    columns = model.blocks[index].down.weight[:, start:start + width]
    if columns.shape != (model.cfg.width, width) or torch.count_nonzero(columns):
        raise ValueError('The GPU projection requires a free matching band')
    model.bands['continued'] = {index: (start, start + width)}
    routes = dict(runtime.metadata['writer_retry_routes'])
    groups = {NAMES[int(row.group)] for row in calibration}
    target_routes = {state: (routes[state], 'continued') if state in routes else 'continued'
                     for state in sorted(groups)}
    target_routes = {**routes, **target_routes}
    output.mkdir(parents=True, exist_ok=False)
    outcome = {'previous': active, 'gpu_report_sha256': file_hash(source_report), 'winner': winner,
               'width': width, 'new_trained_parameters': width * model.cfg.width, 'arms': {}}
    destination = output / 'verificacao.json'
    rows = protected + calibration + held
    frozen = read(Path(active['retention_report']))['checks']['incorporated']['protected']
    if (frozen['changes'] or frozen['cases'] != len(protected)
            or frozen['correct'] != len(protected)):
        raise ValueError('The protected baseline must be verified before band testing')
    available = report['reference']
    if any(available[row.key]['answer'] is None for row in protected):
        raise ValueError('The upstream model missed a protected case')
    before = {row.key: available[row.key] for row in protected}
    write_report(destination, outcome)
    print('Controles protegidos revisados; reavaliando casos de calibração e reserva', flush=True)
    before.update(runtime.write(calibration + held, evaluate, NAMES)['answers'])
    outcome['reference'] = before
    write_report(destination, outcome)
    print('Base em reserva', sum(before[row.key]['answer'] is not None for row in held), '/', len(held), flush=True)
    selected = None
    for method, measures in report['arms'].items():
        weight_path = archive / f'{method}.pt'
        if file_hash(weight_path) != measures['weights_sha256']:
            raise ValueError(f'Kaggle weight checksum differs: {method}')
        weights = torch.load(weight_path, weights_only=True, map_location='cpu')
        if weights.shape != columns.shape or not torch.isfinite(weights).all():
            raise ValueError(f'Invalid trained weights: {method}')
        pending = [row for row in rows if before[row.key]['answer'] is None and NAMES[row.group] in groups]
        with torch.no_grad():
            columns.copy_(weights)
        try:
            retried = runtime.evaluate_writer(pending, evaluate, band='continued') if pending else {}
        finally:
            with torch.no_grad():
                columns.zero_()
        after = before | {key: row for key, row in retried.items() if row['answer'] is not None}
        outcome['arms'][method] = {'calibration': assess(before, after, calibration),
                                  'held': assess(before, after, held),
                                  'retention': assess(before, after, protected),
                                  'output': after, 'weights_sha256': measures['weights_sha256']}
        write_report(destination, outcome)
        result = outcome['arms'][method]['held']
        print(method, result['archived_correct'], '->', result['correct'], '/', result['cases'], flush=True)
        if method == winner:
            selected = weights
    protected_result = outcome['arms'][winner]['retention']
    fresh = outcome['arms'][winner]['held']
    if (protected_result['changes'] or fresh['regressions'] or fresh['correct'] <= fresh['archived_correct']
            or fresh['correct'] < test['comparison']['correct']):
        raise ValueError('Local replay did not confirm retention and positive transfer')
    with torch.no_grad():
        columns.copy_(selected)
    runtime.metadata['writer_retry_routes'] = target_routes
    runtime.metadata['assembled_from'] = active['checkpoint_sha256']
    runtime.metadata['learned_band'] = {'role': 'continued', 'method': winner, 'source_report': file_hash(source_report),
                                       'weights_sha256': report['arms'][winner]['weights_sha256'], 'case_count': len(held)}
    outcome['artifact'] = save_checkpoint(model, output / 'kuma-unificada-500m-v3.pt', runtime.metadata)
    outcome['retention_gate'] = True
    write_report(destination, outcome)
    return outcome['artifact']


def preserved(old, new):
    if isinstance(old, torch.Tensor):
        return isinstance(new, torch.Tensor) and torch.equal(old, new)
    if isinstance(old, dict):
        return isinstance(new, dict) and old.keys() == new.keys() and all(
            preserved(item, new[key]) for key, item in old.items())
    if isinstance(old, (list, tuple)):
        return type(old) is type(new) and len(old) == len(new) and all(
            preserved(a, b) for a, b in zip(old, new, strict=True))
    return old == new


def promote(profile, verification, retention):
    active = read(profile)
    trial = read(verification)
    saved = read(retention)
    artifact = trial['artifact']
    if active['checkpoint_sha256'] != trial['previous']['checkpoint_sha256']:
        raise ValueError('The active Kuma changed during validation')
    checkpoint = Path(artifact['checkpoint'])
    if (not trial['retention_gate'] or not saved['retention_gate']
            or artifact['sha256'] != saved['sha256'] or file_hash(checkpoint) != artifact['sha256']):
        raise ValueError('The candidate needs matching retained weights and outputs')
    if not saved['checks']['quantities']['same']:
        raise ValueError('The persisted quantity skill must be retained')
    draft = read(Path(active['draft_report']))
    if not draft['same']:
        raise ValueError('The active drafting module has not passed its retention check')
    parent = torch.load(active['local_path'], map_location='cpu', weights_only=True, mmap=True)
    candidate = torch.load(checkpoint, map_location='cpu', weights_only=True, mmap=True)
    torch.set_num_threads(2)
    parent_metadata = parent['metadata']
    candidate_metadata = candidate['metadata']
    if parent['config'] != candidate['config'] or candidate_metadata['assembled_from'] != active['checkpoint_sha256']:
        raise ValueError('The candidate does not descend from the active backbone')
    band_layer, (start, end) = next(iter(candidate_metadata['bands']['continued'].items()))
    layer = f'blocks.{band_layer}.down.weight'
    for name, old in parent['weights'].items():
        current = candidate['weights'][name]
        if name == layer:
            matches = torch.equal(old[:, :start], current[:, :start]) and torch.equal(old[:, end:], current[:, end:])
        else:
            matches = torch.equal(old, current)
        if not matches:
            raise ValueError(f'A protected tensor was modified: {name}')
    for role in ('writer', 'quantities', 'technical_draft', 'chat', 'adapters'):
        if not preserved(parent_metadata[role], candidate_metadata[role]):
            raise ValueError(f'The candidate changed an established skill: {role}')
    previous_manifest = verification.parent.parent / f"manifesto-{active['version']}.json"
    if not previous_manifest.exists():
        write_report(previous_manifest, active)
        previous_manifest.chmod(0o400)
    promoted = {**active, 'version': '500m-v3', 'checkpoint': checkpoint.name,
                'checkpoint_sha256': artifact['sha256'], 'local_path': str(checkpoint),
                'bytes': checkpoint.stat().st_size, 'retention_report': str(retention),
                'previous_active_manifest': str(previous_manifest), 'learned_band_report': str(verification),
                'latest_kaggle_version': 382236607}
    write_report(profile, promoted)
    return promoted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(3)
    print(merged(**vars(args)), flush=True)


if __name__ == '__main__':
    main()

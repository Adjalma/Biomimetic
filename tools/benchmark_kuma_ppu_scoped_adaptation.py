"""Compare global and explicitly scoped description updates on the same held pairs."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import encode, measure, update
from tools.train_kuma_ppu_requirement_match import counts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def routed_predictions(base, local, target, rows, batch, threshold):
    """Apply an adapter only to its explicitly selected canonical description."""
    picked = [index for index, (left, _, _) in enumerate(rows) if left == target]
    result = measure(base, rows, batch, threshold)
    if picked:
        subset = [rows[index] for index in picked]
        adapted = measure(local, subset, (batch[0][picked], batch[1][picked]), threshold)
        for index, row in zip(picked, adapted['rows'], strict=True):
            result['rows'][index] = row
        result['accepted_equivalents'] = sum(row['equivalent'] and row['accepted'] for row in result['rows'])
        result['false_equivalences'] = sum(not row['equivalent'] and row['accepted'] for row in result['rows'])
    return result, len(picked)


def run(profile, previous, output):
    settings, prior = read(profile), read(previous)
    if not prior['complete'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('The scoped test requires the matching expanded curriculum')
    partitions = prior['partitions']
    earlier = [row for family in partitions['earlier'] for row in family]
    held = partitions['reserved']
    support = partitions['support']
    if {left for left, _, _ in earlier} & {left for family in held for left, _, _ in family}:
        raise ValueError('Previous families overlap with the selected service scope')
    texts = {text for rows in (earlier, *held, *support) for left, right, _ in rows for text in (left, right)}
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}
    report = {'complete': False, 'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'promoted': False, 'route': 'Explicit canonical ET description; service family recognition is not measured.',
              'adaptation_rate': .2, 'arms': {}}
    for name, metrics in prior['arms'].items():
        weights = previous.with_name(f'{name}.pt')
        if file_hash(weights) != metrics['weights_sha256']:
            raise ValueError(f'Classifier changed: {name}')
        state = torch.load(weights, weights_only=True, map_location='cpu')
        threshold = state['threshold']
        base = nn.Linear(state['state']['weight'].shape[1], 1)
        base.load_state_dict(state['state'], strict=True)

        def batch(rows):
            return encode(rows, vectors, True, requirements=state['ordering_feature'])

        baseline_earlier = measure(base, earlier, batch(earlier), threshold)
        observations = []
        for family, examples in zip(held, support, strict=True):
            target = family[0][0]
            known = [*family, *earlier]
            features = batch(known)
            adapted = deepcopy(base)
            update(adapted, batch(examples), .2)
            scoped, matched = routed_predictions(base, adapted, target, known, features, threshold)
            collected = scoped['rows'][:len(family)]
            retained = scoped['rows'][len(family):]
            active = measure(adapted, family, batch(family), threshold)
            assert collected == active['rows'] and matched == len(family)
            decision_keys = ('et', 'ppu', 'equivalent', 'accepted')
            same_decisions = all(all(a[key] == b[key] for key in decision_keys)
                                 for a, b in zip(retained, baseline_earlier['rows'], strict=True))
            max_drift = max(abs(a['score'] - b['score'])
                            for a, b in zip(retained, baseline_earlier['rows'], strict=True))
            observations.append({'target': target, 'matched': matched,
                                 'new': active,
                                 'retention_identical': same_decisions,
                                 'maximum_score_drift': max_drift,
                                 'global_retention': measure(adapted, earlier, batch(earlier), threshold)})
        reserved = counts([item['new'] for item in observations])
        if reserved != metrics['reserved']['after']:
            raise ValueError(f'The adaptation did not replicate for {name}')
        candidate = {'reserved': reserved, 'base_retention': baseline_earlier, 'observations': observations,
                     'scoped_retention_identical': all(row['retention_identical'] for row in observations),
                     'global_retention_errors': [row['global_retention']['false_equivalences'] for row in observations]}
        report['arms'][name] = candidate
        print(name, reserved, 'scoped identical', candidate['scoped_retention_identical'],
              'global errors', candidate['global_retention_errors'], flush=True)
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

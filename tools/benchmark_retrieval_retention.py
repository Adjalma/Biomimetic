"""Measure guarded few-shot learning and replay with frozen Kuma retrieval features."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from tools.benchmark_evidence_retrieval_meta import Ranker, collection, encode_data
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


DOSES = ((0, 0.), (4, .4), (4, 1.2), (8, .4), (8, 1.2))
POLICIES = ('new_only', 'replay', 'projected_replay')


def gather(batches):
    features, source, target = zip(*batches)
    if any(not torch.equal(value, source[0]) for value in source):
        raise ValueError('Rehearsal batches must use equal source layouts')
    return torch.cat(features), source[0], torch.cat(target)


def gradient(model, batch):
    vector, source, target = batch
    return torch.autograd.grad(F.cross_entropy(model(vector, source), target), tuple(model.parameters()))


def adjust(base, new_cases, old_cases, policy, dose):
    shots, rate = dose
    candidate = deepcopy(base)
    if not shots:
        return candidate
    features, source, target = new_cases
    current = (features[:shots], source, target[:shots])
    fresh = gradient(candidate, current)
    if policy != 'new_only':
        known = gradient(candidate, old_cases)
        if policy == 'replay':
            fresh = tuple((new + old)/2 for new, old in zip(fresh, known, strict=True))
        else:
            overlap = sum((old * new).sum() for new, old in zip(fresh, known, strict=True))
            extent = sum(old.square().sum() for old in known)
            if overlap < 0 and extent > 0:
                fresh = tuple(new - (overlap/extent)*old for new, old in zip(fresh, known, strict=True))
    with torch.no_grad():
        for param, update in zip(candidate.parameters(), fresh, strict=True):
            param.sub_(update, alpha=rate)
    return candidate


@torch.no_grad()
def exact(model, examples):
    vectors, source, target = examples
    return model(vectors, source).argmax(-1) == target


def keep_count(before, after):
    return int((before & ~after).sum())


def trials(base, family, known, rehearsal, *, policy, dose, query_variant, protected, before_known):
    candidate = adjust(base, family[0], rehearsal, policy, dose)
    forgotten = keep_count(before_known, exact(candidate, known))
    selected = base if protected and forgotten else candidate
    before = exact(base, family[query_variant])
    after = exact(selected, family[query_variant])
    return {'former_correct': int(before.sum()), 'correct': int(after.sum()), 'total': len(after),
            'new_hits': int((~before & after).sum()), 'new_losses': keep_count(before, after),
            'known_losses_requested': forgotten, 'known_losses_applied': keep_count(before_known, exact(selected, known)),
            'rollback': bool(forgotten and protected)}


def totals(rows):
    return {key: sum(row[key] for row in rows.values()) for key in (
        'former_correct', 'correct', 'total', 'new_hits', 'new_losses', 'known_losses_applied', 'rollback')}


def compare(base, validation, held, known, rehearsal):
    prior = exact(base, known)
    choices = {}
    for policy in POLICIES:
        attempts = []
        for dose in DOSES:
            decisions = {family: trials(base, data, known, rehearsal, policy=policy, dose=dose, query_variant=1,
                                        protected=True, before_known=prior) for family, data in validation.items()}
            attempts.append({'dose': dose, **totals(decisions)})
        winner = max(attempts, key=lambda e: (e['correct'], -e['rollback'], -e['dose'][0]))
        modes = {}
        for name, protected, dose in (('unprotected', False, (4, 1.2)), ('guarded', True, winner['dose']),
                                      ('guarded_fixed', True, (4, 1.2))):
            rows = {family: trials(base, data, known, rehearsal, policy=policy, dose=dose, query_variant=2,
                                   protected=protected, before_known=prior) for family, data in held.items()}
            modes[name] = {'totals': totals(rows), 'by_family': rows}
        choices[policy] = {'calibration': attempts, 'selected': winner['dose'], 'reserved': modes}
    return {'known_before': int(prior.sum()), 'known_total': len(prior), 'strategies': choices}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    base_sha, adapter_sha = file_hash(args.parent), file_hash(args.adapter)
    prior = json.loads((args.archive/'report.json').read_bytes())
    if (base_sha, adapter_sha) != (prior['base_sha256'], prior['adapter_sha256']):
        raise ValueError('Retrieval archive uses different language weights')
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    data = {split: encode_data(model, rows) for split, rows in collection().items()}
    known = gather([examples[2] for examples in data['train'].values()])
    rehearsal = gather([examples[0] for examples in data['train'].values()])
    report = {'base_sha256': base_sha, 'adapter_sha256': adapter_sha,
              'scope': 'Fictional source retrieval. The rollback gate uses phrasing never trained on. Only reviewed support changes weights.',
              'reference_examples': known[0].shape[0], 'replay_examples': rehearsal[0].shape[0], 'arms': {}}
    for method in ('sequential', 'reptile'):
        for seed in (821, 823, 839):
            name = f'shared_{method}_{seed}'
            checkpoint = args.archive/f'{name}.pt'
            if file_hash(checkpoint) != prior['arms'][name]['sha256']:
                raise ValueError(f'Retrieval weights changed for {name}')
            saved = torch.load(checkpoint, weights_only=True, map_location='cpu')
            ranker = Ranker(saved['width'], saved['channels'], saved['separate_sources']).eval()
            ranker.load_state_dict(saved['state'], strict=True)
            observed = compare(ranker, data['validation'], data['test'], known, rehearsal)
            report['arms'][name] = observed
            print('RETRIEVAL RETENTION', name,
                  {policy: [section['reserved'][mode]['totals']['correct'] for mode in ('unprotected', 'guarded', 'guarded_fixed')]
                   for policy, section in observed['strategies'].items()}, flush=True)
            write_report(args.output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'archive', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('Use a positive thread budget')
    torch.set_num_threads(args.threads)
    run(args)

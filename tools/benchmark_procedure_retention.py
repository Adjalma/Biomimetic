"""Measure forgetting inside active Kuma 198M experts over two new service families."""
import argparse
from itertools import cycle
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.procedure_expert import ProcedureExpert
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_procedure_expert import combine, episode_cache, measure, update
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import GROUPS, case, restore, state
from tools.train_procedure_staircase import write_report


def distinct_starts(first, split, families):
    selected = {}
    for index in range(first, first + 500):
        family = case(index, GROUPS[0], split, 2).source['et_items'][0]['service']
        selected.setdefault(family, index)
        if len(selected) == families:
            return list(selected.values())
    raise ValueError(f'Insufficient distinct {split} service families')


def prepare(model, first, split):
    family, support, examples, choices = episode_cache(model, first, split)
    return {'family': family, 'support': support, 'ids': {example.item for example in examples},
            'choices': choices}


def adapt_sequence(branch, output, params, archive, stages, *, replay, repeats):
    practice = list(archive)

    def evaluate(checkpoints):
        return {task['family']: measure(branch, output, len(task['choices']), task['choices'])
                for task in checkpoints}

    result = [{'phase': 'initial', 'scores': evaluate([*archive, *stages])}]
    for stage in stages:
        optimizer = torch.optim.AdamW(params, lr=0.001)
        memories = cycle([entry for row in practice for entry in row['support']])
        for _ in range(repeats):
            for support in stage['support']:
                companion = next(memories) if replay else support
                update(branch, output, optimizer, combine([support, companion]), 0.8)
        practice.append(stage)
        result.append({'phase': stage['family'], 'scores': evaluate([*archive, *stages]),
                       'previous_families': [row['family'] for row in practice[:-1]]})
    return result


def run(parent, adapter, expert_paths, output, *, repeats):
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).eval()
    parent_sha, adapter_sha = file_hash(parent), file_hash(adapter)
    original_norm = model.norm
    archive = [prepare(model, i, 'train') for i in distinct_starts(3090000, 'train', 2)]
    stages = [prepare(model, i, 'test') for i in distinct_starts(3110000, 'test', 2)]
    all_cases = [row['ids'] for row in [*archive, *stages]]
    if len(set.union(*all_cases)) != sum(map(len, all_cases)):
        raise ValueError('Overlapping evaluation item identifiers')

    report = {'base_sha256': parent_sha, 'adapter_sha256': adapter_sha,
              'scope': 'Fictional cases, four-response ranking inside the active writing expert.',
              'established_families': [task['family'] for task in archive],
              'new_families': [task['family'] for task in stages],
              'steps_per_phase': repeats * len(stages[0]['support']),
              'arms': {}}
    for path in expert_paths:
        saved = torch.load(path, weights_only=True, map_location='cpu')
        if (saved['base_sha256'], saved['adapter_sha256']) != (parent_sha, adapter_sha) or not saved['gated']:
            raise ValueError('Incompatible gated writer')
        branch = ProcedureExpert(original_norm, model.cfg.width, saved['rank'], gated=True)
        branch.load_state_dict(saved['state'], strict=True)
        params = [p for p in branch.parameters() if p.requires_grad]
        initial = state(params)
        for reverse in (False, True):
            order = list(reversed(stages)) if reverse else stages
            for replay in (False, True):
                restore(params, initial)
                key = f"{saved['method']}_{'replay' if replay else 'new_only'}_{'reverse' if reverse else 'forward'}"
                history = adapt_sequence(branch, model.output, params, archive, order, replay=replay, repeats=repeats)
                report['arms'][key] = {'expert_sha256': file_hash(path), 'history': history}
                old = report['established_families']
                gains = [
                    sum(row['scores'][label]['correct'] for label in old) for row in history
                ]
                final = [history[-1]['scores'][row['family']]['correct'] for row in order]
                print('RETENTION', key, gains, 'NEW', final, flush=True)
                write_report(output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('experts', nargs=2, type=Path)
    parser.add_argument('--repeats', type=int, default=4)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('Positive adaptation budget required')
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.experts, args.output, repeats=args.repeats)

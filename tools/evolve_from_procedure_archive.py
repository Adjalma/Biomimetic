"""Propose localized growth from a tested writer and measure it against matched controls."""
from collections import defaultdict
import json
from pathlib import Path
import random

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import action_update, cache, rate, reply, samples
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import GROUPS, old_answers
from tools.train_procedure_staircase import write_report


def score(model, branch, cases):
    model.norm = branch
    return [reply(model, branch, row, row.group) for row in cases]


def per_action(records):
    by_action = defaultdict(list)
    for result in records:
        by_action[result['expected_group']].append(result)
    return {group: [rate(rows), len(rows)] for group, rows in by_action.items()}


def original_writer(norm, model, weights, device):
    branch = ConditionedProcedure(norm, model.cfg.width, weights['rank'], weights['routes']).to(device)
    branch.load_state_dict(weights['state'], strict=True)
    return branch.requires_grad_(False)


def train_and_check(model, branch, route, examples, device, *, initial, other_actions):
    params = [param for param in branch.parameters() if param.requires_grad]
    opt = torch.optim.AdamW(params, lr=0.0012, weight_decay=0.0)
    check = torch.linspace(-1, 1, 5*model.cfg.width, device=device).view(5, model.cfg.width)
    with torch.no_grad():
        identity = all(torch.equal(branch.features(check,g), initial.features(check,g)) for g in GROUPS)
    if not identity:
        raise ValueError('A candidate changed its parent before training')
    history = []
    for rows in examples:
        history.append(action_update(branch, model, opt, (route, rows), device))
    with torch.no_grad():
        retained = all(torch.equal(branch.features(check,g), initial.features(check,g)) for g in other_actions)
    return {'initial_identity': identity, 'other_action_hidden_identical': retained,
            'registered_trainable': sum(param.numel() for param in params),
            'steps': len(examples), 'last_loss': history[-1]}


def run(parent, adapter, previous, output, *, device='cuda', steps=120, transfer=None):
    tested = json.loads((previous/'report.json').read_text())
    pair = file_hash(parent), file_hash(adapter)
    if pair != (tested['base_sha256'], tested['adapter_sha256']):
        raise ValueError('Incompatible archive for structural continuation')
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    baseline_history = old_answers(model)
    norm = model.norm
    source_name = next(name for name in tested['validation_leaders'] if name.startswith('split_'))
    if transfer is not None:
        comparison = json.loads(transfer.read_text())
        if pair != (comparison['base_sha256'], comparison['adapter_sha256']):
            raise ValueError('Incompatible transfer experiment for mutation selection')
        split_arms = [name for name in comparison['arms'] if name.startswith('split_')]
        source_name = max(split_arms, key=lambda name: sum(
            rate(row['after']) for row in comparison['arms'][name]['families']))
    path = previous/f'{source_name}.pt'
    weights = torch.load(path, map_location=device, weights_only=True)
    initial = original_writer(norm, model, weights, device)
    calibration = [row for row in samples(6200000, 4, 'validation') if row.group in GROUPS]
    sealed = [row for row in samples(6220000, 8, 'test') if row.group in GROUPS]
    before = score(model, initial, calibration)
    strengths = per_action(before)
    priority = (1, 3, 7, 0)
    target = min(GROUPS, key=lambda group: (strengths[group][0] / strengths[group][1], priority.index(group)))
    report = {'base_sha256': pair[0], 'adapter_sha256': pair[1], 'starting_writer': source_name,
              'starting_writer_sha256': file_hash(path), 'selected_with_transfer': transfer is not None,
              'target': target, 'parent_calibration': before,
              'parent_reserved': score(model, initial, sealed), 'arms': {},
              'scope': 'Verified actions and separate fictitious calibration, training and reserved cases.'}
    print('GROWTH TARGET', target, strengths, flush=True)
    write_report(output/'report.json', report)
    if strengths[target][0] == strengths[target][1]:
        report['decision'] = 'no_growth_needed_on_calibration'
        write_report(output/'report.json', report)
        return
    train_rows = [row for row in samples(6210000, 96, 'train') if row.group == target]
    features = cache(model, train_rows, device)
    rng = random.Random(479581)
    schedule = [rng.sample(features, 8) for _ in range(steps)]
    other = [group for group in GROUPS if group != target]
    for name in ('reuse_condition', 'shared_growth', 'localized_growth'):
        torch.manual_seed(5726)
        if name == 'reuse_condition':
            candidate = original_writer(norm, model, weights, device)
            candidate.condition.weight.requires_grad_(True)
            effective = model.cfg.width
        else:
            actions = (target,) if name == 'localized_growth' else tuple(range(len(weights['routes'])))
            candidate = ProcedureGrowth(initial, model.cfg.width, 32, actions).to(device)
            effective = sum(param.numel() for param in candidate.parameters() if param.requires_grad)
        record = train_and_check(model, candidate, target, schedule, device, initial=initial, other_actions=other)
        record['effective_update_parameters'] = effective
        record['calibration'] = score(model, candidate, calibration)
        record['reserved'] = score(model, candidate, sealed)
        report['arms'][name] = record
        torch.save({'state': candidate.state_dict(), 'candidate': name, 'target': target,
                    'parent_sha256': pair[0], 'parent_writer_sha256': report['starting_writer_sha256']},
                   output/f'{name}.pt')
        print('GROWTH', name, per_action(record['calibration']), per_action(record['reserved']),
              record['other_action_hidden_identical'], flush=True)
        write_report(output/'report.json', report)
    final_history = old_answers(model)
    report['old_identical'] = all(final_history[q]['draft'] == row['draft'] for q, row in baseline_history.items())

    def passes(split, original):
        competitors = (per_action(original), per_action(report['arms']['reuse_condition'][split]),
                       per_action(report['arms']['shared_growth'][split]))
        local = per_action(report['arms']['localized_growth'][split])
        return local[target][0] > max(result[target][0] for result in competitors) and all(
            local[group][0] >= competitors[0][group][0] for group in other)

    report['eligible_for_research'] = (report['old_identical']
                                       and passes('calibration', before)
                                       and passes('reserved', report['parent_reserved']))
    report['decision'] = 'localized_growth' if report['eligible_for_research'] else 'keep_initial_writer'
    write_report(output/'report.json', report)
    print('GROWTH COMPLETE', report['decision'], report['old_identical'], flush=True)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'previous', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--device', choices=('cpu','cuda'), default='cuda')
    args = parser.parse_args()
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.previous, args.output, device=args.device)

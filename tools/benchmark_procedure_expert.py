"""Compare parameter-matched procedural residuals on frozen Kuma 198M."""
import argparse
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from kuma_native.growth import parameter_count
from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from kuma_native.procedure_expert import ProcedureExpert
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_decoder_meta import GROUPS, case, compare_old, old_answers, restore, scores, state
from tools.train_procedure_staircase import VARIANTS, evaluate, write_report


SEED = 998003
DOSES = (0, 2, 4, 8)
ACTION_BYTES = tuple(ByteCodec.encode(VARIANTS[group][3][0][0])[0] for group in GROUPS)


def family_cases(start, count, split, wording):
    first = case(start, GROUPS[0], split, wording)
    family = first.source['et_items'][0]['service']
    rows = []
    for scenario in range(start, start + 300):
        row = case(scenario, GROUPS[0], split, wording)
        if row.source['et_items'][0]['service'] == family:
            rows.extend(case(scenario, group, split, wording) for group in GROUPS)
            if len(rows) == count:
                return family, rows
    raise ValueError('Insufficient distinct cases for the episode')


@torch.no_grad()
def cache_rows(model, rows):
    """Record only frozen hidden states used by each reply target."""
    x, y = tensors(rows, 'cpu')
    hidden = model.embedding(x)
    for block in model.blocks:
        hidden = block(hidden)
    return [(h[labels.ne(-100)], labels[labels.ne(-100)]) for h, labels in zip(hidden, y)]


def pool(model, cases):
    # Sequence padding affects throughput only. Causal attention cannot see it.
    encoded = {}
    for start in range(0, len(cases), 4):
        part = cases[start:start+4]
        features = cache_rows(model, [(row.prompt, row.target) for row in part])
        encoded.update((row.prompt, entry) for row, entry in zip(part, features))
    return encoded


def combine(entries):
    h, y = zip(*entries)
    return torch.cat(h), torch.cat(y)


def update(branch, output, optimizer, item, action_weight):
    optimizer.zero_grad(set_to_none=True)
    h, y = item
    logits = output(branch.procedure_features(h))
    loss = F.cross_entropy(logits, y)
    if action_weight:
        # The first byte is a space; the next byte starts the technical action.
        starts = torch.cat([y.new_zeros(1), (y[:-1] == ByteCodec.eos).nonzero().flatten()+1]) + 1
        choices = y.new_tensor(ACTION_BYTES)
        expected = y[starts, None].eq(choices)
        if not expected.sum(1).eq(1).all():
            raise ValueError('Every target needs a distinct action prefix')
        loss = loss + action_weight * F.cross_entropy(logits[starts][:, choices], expected.long().argmax(1))
    if not torch.isfinite(loss):
        raise ValueError('Nonfinite procedural loss')
    loss.backward()
    torch.nn.utils.clip_grad_norm_(branch.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()
    return float(loss.detach())


def train(branch, output, plan, eligible, meta, action_weight):
    losses = []
    for a, b in plan:
        common = state(eligible)
        fast_states = []
        for episode in (a, b):
            if meta:
                restore(eligible, common)
            optimizer = torch.optim.AdamW(eligible, lr=0.002)
            for item in episode:
                losses.append(update(branch, output, optimizer, item, action_weight))
            if meta:
                fast_states.append(state(eligible))
        if meta:
            restore(eligible, [w.lerp(torch.stack(values).mean(0), 0.7)
                               for w, values in zip(common, zip(*fast_states))])
    return losses


@torch.no_grad()
def measure(branch, output, case_count, options):
    correct = []
    gold_losses = []
    for index in range(case_count):
        gold, choices = options[index]
        errors = [float(F.cross_entropy(output(branch.procedure_features(h)), y))
                  for h, y in choices]
        picked = min(range(len(errors)), key=errors.__getitem__)
        gold_losses.append(errors[gold])
        correct.append(picked == gold)
    return {'correct': sum(correct), 'total': case_count, 'target_loss_per_byte': sum(gold_losses)/case_count}


def episode_cache(model, start, split):
    family, rows = family_cases(start, 12, split, 2)
    support, query = rows[:8], rows[8:]
    if ({x.item for x in support} & {x.item for x in query}
            or {x.prompt for x in support} & {x.prompt for x in query}):
        raise ValueError('Overlapping support and query')
    by_prompt = pool(model, support)
    targets = [VARIANTS[group][3][0] for group in GROUPS]
    actions = [(GROUPS.index(row.group), cache_rows(model, [(row.prompt, target) for target in targets]))
               for row in query]
    return family, [combine([by_prompt[row.prompt] for row in support[i:i+2]])
                    for i in range(0, 8, 2)], query, actions


def evaluate_episode(branch, model, eligible, task, *, action_weight, free=False):
    family, support, query, options = task
    weights = state(eligible)
    result = {'family': family, 'curve': {}}
    try:
        result['curve']['0'] = measure(branch, model.output, len(query), options)
        optimizer = torch.optim.AdamW(eligible, lr=0.001)
        for step, batch in enumerate(support, 1):
            update(branch, model.output, optimizer, batch, action_weight)
            if 2 * step in DOSES:
                result['curve'][str(step*2)] = measure(branch, model.output, len(query), options)
        if free:
            with branch.activate():
                result['free_after_8'] = evaluate(model, query)
    finally:
        restore(eligible, weights)
    return result


def research_decision(report):
    """Choose the recipes on validation, then check technical gains in free replies."""
    def leader(architecture):
        def outcome(name):
            value = report['cells'][name]['validation']['curve']['8']
            return value['correct'], -value['target_loss_per_byte']
        return max((f'{architecture}_sequential', f'{architecture}_reptile'), key=outcome)

    control, candidate = leader('linear'), leader('gated_ffn')
    reference = [scores(rows) for rows in report['reference_free']]
    simple = [scores(task['free_after_8']) for task in report['cells'][control]['reserved']]
    extra = [scores(task['free_after_8']) for task in report['cells'][candidate]['reserved']]
    return {'validation_selected_control': control, 'validation_selected_candidate': candidate,
            'reference_free_by_family': reference, 'control_free_by_family': simple,
            'candidate_free_by_family': extra,
            'structural_gain_supported': report['identical_historical_answers']
            and all(a >= max(b, c) for a, b, c in zip(extra, simple, reference))
            and sum(extra) > max(sum(simple), sum(reference))}


def run(parent, adapter, output, *, action_weight=0.):
    output.mkdir(parents=True)
    torch.manual_seed(SEED)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False)
    original_norm = model.norm
    base_size = parameter_count(model)
    exercises = [family_cases(90000 + i * 500, 4, 'train', i % 2)[1] for i in range(12)]
    encoded = pool(model, [row for episode in exercises for row in episode])
    tasks = [[combine([encoded[row.prompt] for row in episode[i:i+2]]) for i in (0, 2)]
             for episode in exercises]
    rng = random.Random(SEED)
    plan = [rng.sample(tasks, 2) for _ in range(30)]
    validation = episode_cache(model, 98001, 'validation')
    offset = 10000 if action_weight else 0
    reserved_a = episode_cache(model, 99501 + offset, 'test')
    start = next(i for i in range(100000 + offset, 100300 + offset)
                 if case(i, GROUPS[0], 'test', 2).source['et_items'][0]['service'] != reserved_a[0])
    reserved = [reserved_a, episode_cache(model, start, 'test')]
    report = {'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter), 'seed': SEED,
              'base_parameters': base_size, 'train_example_count': len(encoded), 'action_weight': action_weight,
              'train_updates_per_arm': 4 * len(plan), 'scope': 'Transfer to unseen fictional service families with verified facts.',
              'validation_family': validation[0], 'reserved_families': [task[0] for task in reserved], 'cells': {}}
    print('DATA', len(encoded), 'validation', validation[0], 'reserved', report['reserved_families'], flush=True)
    baseline_old = old_answers(model)
    report['reference_old'] = baseline_old
    report['reference_free'] = [evaluate(model, task[2]) for task in reserved]
    write_report(output/'report.json', report)
    branches = {}
    finalists = {}
    for label, gated in (('linear', False), ('gated_ffn', True)):
        torch.manual_seed(SEED)
        branch = ProcedureExpert(original_norm, model.cfg.width, 64, gated=gated)
        model.norm = branch
        branches[label] = branch
        eligible = [p for p in branch.parameters() if p.requires_grad]
        origin = state(eligible)
        for method in ('sequential', 'reptile'):
            restore(eligible, origin)
            history = train(branch, model.output, plan, eligible, meta=method == 'reptile',
                            action_weight=action_weight)
            tag = f'{label}_{method}'
            row = {'trainable_parameters': sum(p.numel() for p in eligible), 'last_training_loss': history[-1],
                   'validation': evaluate_episode(branch, model, eligible, validation, action_weight=action_weight)}
            report['cells'][tag] = row
            finalists[tag] = state(eligible)
            path = output/f'{tag}.pt'
            torch.save({'base_sha256': report['base_sha256'], 'adapter_sha256': report['adapter_sha256'],
                        'gated': gated, 'rank': 64, 'method': method, 'state': branch.state_dict()}, path)
            print('VALIDATION', tag, row['validation']['curve'], flush=True)
            write_report(output/'report.json', report)
    for tag, row in report['cells'].items():
        branch = branches[tag.rsplit('_', 1)[0]]
        model.norm = branch
        eligible = [p for p in branch.parameters() if p.requires_grad]
        restore(eligible, finalists[tag])
        row['reserved'] = [evaluate_episode(branch, model, eligible, task, action_weight=action_weight, free=True)
                           for task in reserved]
        print('RESERVED', tag, [[value['correct'] for value in task['curve'].values()] for task in row['reserved']],
              'FREE', sum(scores(task['free_after_8']) for task in row['reserved']), 8, flush=True)
        write_report(output/'report.json', report)
    old = old_answers(model)  # The opt-in route is inactive on historical questions.
    report['retention'] = old
    report['retention_changes'] = compare_old(baseline_old, old)
    report['identical_historical_answers'] = all(old[q]['answer'] == r['answer'] for q, r in baseline_old.items())
    report['decision'] = research_decision(report)
    write_report(output/'report.json', report)
    print('HISTORICAL', scores(old.values()), len(old), report['identical_historical_answers'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--action-loss', action='store_true')
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.output, action_weight=0.8 if args.action_loss else 0.)

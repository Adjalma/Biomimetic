"""Train unrestricted opening words after diagnosing early decoding errors in Kuma 198M."""
import argparse
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import random
import time

import torch
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from kuma_native.procedure_expert import ProcedureExpert
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_procedure_expert import ACTION_BYTES, family_cases
from tools.train_conditioned_procedures import FINDING_TEXT, cache, pack
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import FINDINGS, GROUPS, case, old_answers, restore, state
from tools.train_procedure_staircase import checked, write_report


def train_step(expert, output, optimizer, rows, device, *, opening_weight):
    hidden, labels = pack(rows, device)
    optimizer.zero_grad(set_to_none=True)
    logits = output(expert.procedure_features(hidden))
    losses = F.cross_entropy(logits, labels, reduction='none')
    pattern = torch.zeros(len(labels), device=device)
    start = 0
    positions = []
    for _, target in rows:
        positions.append(start + 1)
        first_word_end = target[1:].eq(ByteCodec.encode(' ')[0]).nonzero()[0, 0].item() + 1
        pattern[start + 1:start + first_word_end] = 1.
        start += len(target)
    at = labels.new_tensor(positions)
    vocab = labels.new_tensor(ACTION_BYTES)
    expected = labels[at, None].eq(vocab)
    if not expected.sum(1).eq(1).all():
        raise ValueError('Every target needs its canonical starting action')
    action_loss = F.cross_entropy(logits[at][:, vocab], expected.long().argmax(1))
    if opening_weight:
        weight = 1 + opening_weight * pattern
        objective = (losses * weight).sum() / weight.sum() + 0.8 * action_loss
    else:
        objective = losses.mean() + 0.8 * action_loss
    if not torch.isfinite(objective):
        raise ValueError('Non-finite procedural training objective')
    objective.backward()
    torch.nn.utils.clip_grad_norm_(expert.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()


def examples(start, count, split):
    rows = []
    for index in range(start, start + count):
        for group in GROUPS:
            wording = index % 2 if split == 'train' else 2
            row = case(index, group, split, wording)
            prompt = row.prompt.replace(FINDINGS[group][wording], FINDING_TEXT[group][wording], 1)
            rows.append(replace(row, prompt=prompt))
    return rows


def make_schedule(rows, encoded, rounds):
    by_family = defaultdict(list)
    for row, tokens in zip(rows, encoded):
        by_family[row.source['et_items'][0]['service']].append(tokens)
    rng = random.Random(56178)
    return [[ [rng.choices(by_family[family], k=6) for _ in range(3)]
              for family in rng.sample(sorted(by_family), 2)] for _ in range(rounds)]


def fit(expert, model, params, schedule, device, *, meta, opening_weight):
    for round_plan in schedule:
        anchor = state(params) if meta else None
        endpoints = []
        for episode in round_plan:
            if meta:
                restore(params, anchor)
            optimizer = torch.optim.AdamW(params, lr=0.0008)
            for batch in episode:
                train_step(expert, model.output, optimizer, batch, device, opening_weight=opening_weight)
            if meta:
                endpoints.append(state(params))
        if meta:
            restore(params, [w.lerp(torch.stack(v).mean(0), 0.7) for w, v in zip(anchor, zip(*endpoints))])


def split_families(start, split, count):
    groups = {}
    for index in range(start, start + 500):
        row = case(index, GROUPS[0], split, 2)
        label = row.source['et_items'][0]['service']
        if label not in groups:
            _, cases = family_cases(index, 4, split, 2)
            groups[label] = [replace(r, prompt=r.prompt.replace(FINDINGS[r.group][2], FINDING_TEXT[r.group][2], 1))
                             for r in cases]
        if len(groups) == count:
            return groups
    raise ValueError(f'Could not find {count} service families in {split}')


@torch.inference_mode()
def evaluate(model, expert, batches, device):
    result = {}
    with expert.activate(), torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
        for family, rows in batches.items():
            observations = []
            for row in rows:
                draft = model.generate(row.prompt, 145, valid_utf8=True)
                technical, grounded = checked(row, draft)
                expected = row.target.split()[0].casefold()
                first = draft.split()[0].casefold() if draft.strip() else ''
                observations.append({'item': row.item, 'action': row.group, 'first_word_correct': first == expected,
                                     'technical_valid': technical, 'draft': draft, 'bound': grounded})
            result[family] = observations
    return result


def counts(result):
    rows = [observation for family in result.values() for observation in family]
    return tuple(sum(row[key] for row in rows) for key in ('first_word_correct', 'technical_valid')) + (len(rows),)


def run(parent, adapter, output, *, device, scenes, rounds, expert_file=None):
    output.mkdir(parents=True)
    started = time.monotonic()
    torch.manual_seed(56178)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    old = old_answers(model)
    base_sha, adapter_sha = file_hash(parent), file_hash(adapter)
    saved = {'base_sha256': base_sha, 'adapter_sha256': adapter_sha, 'rank': 64, 'gated': True}
    if expert_file is not None:
        saved = torch.load(expert_file, map_location='cpu', weights_only=True)
        if (saved['base_sha256'], saved['adapter_sha256']) != (base_sha, adapter_sha):
            raise ValueError('Incompatible expert checkpoint')
    expert = ProcedureExpert(model.norm, model.cfg.width, saved['rank'], gated=saved['gated']).to(device)
    if expert_file is not None:
        expert.load_state_dict(saved['state'], strict=True)
    model.norm = expert
    params = [p for p in expert.parameters() if p.requires_grad]
    initial = state(params)
    training = examples(3210000, scenes, 'train')
    schedule = make_schedule(training, cache(model, training, device), rounds)
    validation = split_families(3220000, 'validation', 2)
    reserved = split_families(3230000, 'test', 4)
    report = {'base_sha256': base_sha, 'adapter_sha256': adapter_sha,
              'initial_expert_sha256': file_hash(expert_file) if expert_file is not None else None,
              'device': device, 'examples': len(training), 'steps_per_arm': 6 * rounds,
              'scope': 'Unguided Portuguese generation from verified observations in fictional ET/PPU families.',
              'validation': {}, 'reserved': {}}
    report['validation']['parent'] = evaluate(model, expert, validation, device)
    write_report(output/'report.json', report)
    for name, weight, meta in (('control_sequential', 0., False), ('opening_sequential', 6., False),
                               ('control_reptile', 0., True), ('opening_reptile', 6., True)):
        restore(params, initial)
        fit(expert, model, params, schedule, device, meta=meta, opening_weight=weight)
        report['validation'][name] = evaluate(model, expert, validation, device)
        torch.save({**saved, 'state': expert.state_dict(), 'method': name}, output/f'{name}.pt')
        print('OPENING VALIDATION', name, counts(report['validation'][name]), flush=True)
        write_report(output/'report.json', report)

    def order(name):
        first, accepted, _ = counts(report['validation'][name])
        return accepted, first

    candidates = [max((f'{mode}_sequential', f'{mode}_reptile'), key=order) for mode in ('control', 'opening')]
    report['selected'] = candidates
    for name in ('parent', *candidates):
        if name == 'parent':
            restore(params, initial)
        else:
            trained = torch.load(output/f'{name}.pt', map_location=device, weights_only=True)
            expert.load_state_dict(trained['state'], strict=True)
        report['reserved'][name] = evaluate(model, expert, reserved, device)
        print('OPENING RESERVED', name, counts(report['reserved'][name]), flush=True)
        write_report(output/'report.json', report)
    retained = old_answers(model)
    report['historical_identical'] = all(row['draft'] == retained[q]['draft'] for q, row in old.items())
    report['seconds'] = round(time.monotonic() - started, 2)
    write_report(output/'report.json', report)
    print('OPENING COMPLETE', report['historical_identical'], report['seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--expert', type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    parser.add_argument('--scenes', type=int, default=44)
    parser.add_argument('--rounds', type=int, default=55)
    args = parser.parse_args()
    if args.scenes < 8 or args.rounds < 1:
        parser.error('Use at least eight training scenes and one round')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.output, device=args.device, scenes=args.scenes,
        rounds=args.rounds, expert_file=args.expert)

"""Test the same item memory after the decoder and inside its last feed-forward layer."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
from pathlib import Path
import time

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_memory import ProcedureMemory
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import action_update, train
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_decoder_meta import old_answers, restore, state
from tools.train_procedure_memory import RESERVED, TRAIN, VALIDATE, collection, make_plan, refs
from tools.train_procedure_staircase import VARIANTS, write_report


class FeedForwardReadout(nn.Module):
    def __init__(self, memory, last, norm):
        super().__init__()
        self.memory = memory
        self.last = last
        self.norm = norm

    def features(self, hidden, plans):
        adapted = self.memory.features(hidden, plans)
        return self.norm(hidden + self.last.down(F.silu(self.last.gate(adapted)) * self.last.up(adapted)))


@torch.no_grad()
def cache_sites(model, rows):
    """Freeze the backbone once and retain the two comparable hidden-state positions."""
    result = {'after_decoder': [], 'last_ffn': []}
    pending = []
    hook = model.blocks[-1].ffn_norm.register_forward_pre_hook(lambda _, args: pending.append(args[0]))
    try:
        for start in range(0, len(rows), 10):
            batch = rows[start:start+10]
            token_ids, labels = tensors([(row.prompt, row.target) for row in batch], 'cpu')
            hidden = model.embedding(token_ids)
            for block in model.blocks:
                hidden = block(hidden)
            positions = {'after_decoder': hidden, 'last_ffn': pending.pop()}
            for site, representation in positions.items():
                for item, label in zip(representation, labels, strict=True):
                    mask = label.ne(-100)
                    result[site].append((item[mask].to(torch.float16), label[mask]))
            if (start//10 + 1) % 10 == 0:
                print('PLACEMENT FEATURES', min(start+10, len(rows)), len(rows), flush=True)
    finally:
        hook.remove()
    return result


@contextmanager
def placed(model, memory, site):
    parent, attribute = (model, 'norm') if site == 'after_decoder' else (model.blocks[-1], 'ffn_norm')
    original = getattr(parent, attribute)
    setattr(parent, attribute, memory)
    try:
        yield
    finally:
        setattr(parent, attribute, original)


@torch.inference_mode()
def replies(model, memory, rows, site):
    grouped = defaultdict(list)
    for example in rows:
        grouped[example.groups].append(example)
    records = []
    with placed(model, memory, site):
        for pair, examples in grouped.items():
            allowed = {value.casefold() for value in refs(pair)}
            with memory.activate(pair):
                raw = model.generate_many([row.prompt for row in examples], 245, valid_utf8=True,
                                          prefix_ok=exact_reply_prefix(allowed))
            for example, paragraph in zip(examples, raw, strict=True):
                evidence = dict(zip(('I', 'J'), example.items, strict=True))
                answer = render_reply(paragraph, evidence) if paragraph.strip().casefold() in allowed else None
                records.append({'pair': pair, 'items': example.items, 'answer': answer, 'draft': paragraph})
    return records


def measure(model, branch, fit, paired, site):
    parameters = [p for p in branch.parameters() if p.requires_grad]
    anchor = state(parameters)
    tasks = defaultdict(list)
    for case, states in paired:
        tasks[case.groups].append((case, states))
    output = {'before': [], 'after': []}
    try:
        for rows in tasks.values():
            restore(parameters, anchor)
            queries = [case for case, _ in rows[8:]]
            output['before'].extend(replies(model, branch, queries, site))
            optimizer = torch.optim.AdamW(parameters, lr=.0008)
            for row, features in rows[:8]:
                action_update(fit, model, optimizer, (row.groups, [features]), 'cpu')
            output['after'].extend(replies(model, branch, queries, site))
    finally:
        restore(parameters, anchor)
    output['hits'] = {phase: sum(row['answer'] is not None for row in output[phase]) for phase in ('before', 'after')}
    output['cases'] = len(output['after'])
    return output


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    training = collection(7810000, TRAIN, 5, 'train')
    validation = collection(7830000, (VALIDATE,), 10, 'validation')
    testing = collection(7870000, RESERVED, 11, 'test')
    report = {'base_sha256': file_hash(args.parent), 'adapter_sha256': file_hash(args.adapter),
              'scope': 'Matched Reptile on fictitious two-item procedures. The finding for each item is verified in the fixture.',
              'train_cases': len(training), 'train_updates_per_site': 6*args.rounds, 'arms': {}}
    report_path = args.output/'report.json'
    if args.resume:
        previous = json.loads(report_path.read_text())
        if any(previous[key] != report[key] for key in ('base_sha256', 'adapter_sha256', 'train_cases', 'train_updates_per_site')):
            raise ValueError('Interrupted placement study uses different weights or budgets')
        report = previous
    report['early_rejection_of_impossible_replies'] = True
    write_report(report_path, report)
    features = None
    valid_features = cache_sites(model, validation)
    test_features = cache_sites(model, testing)
    original_answers = old_answers(model)
    for site in valid_features:
        arm = report['arms'].get(site)
        if arm is not None and 'prior_outputs_identical' in arm:
            continue
        torch.manual_seed(6323)
        base_norm = model.norm if site == 'after_decoder' else model.blocks[-1].ffn_norm
        adapter = ProcedureMemory(base_norm, model.cfg.width, 96, len(VARIANTS), attention=True).eval()
        fit = adapter if site == 'after_decoder' else FeedForwardReadout(adapter, model.blocks[-1], model.norm)
        path = args.output/f'{site}.pt'
        if arm is None:
            if features is None:
                features = cache_sites(model, training)
            schedule = make_plan(training, features[site], args.rounds)
            losses = train(fit, model, schedule, 'cpu', meta=True)
            torch.save({'state': adapter.state_dict(), 'rank': 96, 'site': site,
                        'base_sha256': report['base_sha256'], 'adapter_sha256': report['adapter_sha256']}, path)
            arm = {'trainable': sum(p.numel() for p in adapter.parameters() if p.requires_grad),
                   'final_loss': losses[-1], 'sha256': file_hash(path)}
            report['arms'][site] = arm
            write_report(report_path, report)
            print('PLACEMENT TRAINED', site, arm['trainable'], flush=True)
        else:
            if file_hash(path) != arm['sha256']:
                raise ValueError(f'Interrupted checkpoint changed for {site}')
            stored = torch.load(path, weights_only=True, map_location='cpu')
            adapter.load_state_dict(stored['state'], strict=True)
        if 'validation' not in arm:
            arm['validation'] = measure(model, adapter, fit, zip(validation, valid_features[site], strict=True), site)
            write_report(report_path, report)
        arm['reserved'] = measure(model, adapter, fit, zip(testing, test_features[site], strict=True), site)
        with placed(model, adapter, site):
            arm['prior_outputs_identical'] = old_answers(model) == original_answers
        print('PLACEMENT RESERVED', site, arm['reserved']['hits'], arm['reserved']['cases'],
              arm['prior_outputs_identical'], flush=True)
        write_report(report_path, report)
    report['seconds'] = round(time.monotonic()-started, 2)
    write_report(report_path, report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--rounds', type=int, default=70)
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if min(args.rounds, args.threads) < 1:
        parser.error('Use positive compute budgets')
    torch.set_num_threads(args.threads)
    run(args)

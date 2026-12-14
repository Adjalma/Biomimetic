"""Matched sequential, Reptile and first-order MAML on raw fictional ET/PPU observations."""
import argparse
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.technical_audit import audit_technical_pair
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_decoder_meta import GROUPS
from tools.train_procedure_staircase import FAMILIES, VARIANTS, exercise, write_report


def observed(scenario, group, split):
    row = exercise(scenario * 10 + group, split, scenario=scenario)
    source = row.source
    et, ppu, measured = source['et_items'][0], source['ppu'], source['measurement']
    rng = random.Random(scenario)
    amount = rng.choice((0, 4, 24, 75, 105, 250))
    et['quantity'] = str(amount) if group != 1 else None
    for item in ppu:
        item['quantity'] = str(amount + rng.choice((2, 5, 12))) if group == 7 else str(amount)
    audits = audit_technical_pair([et], ppu, measured)
    if {x['code'] for x in audits['findings']} != ({row.code} if row.code else set()):
        raise ValueError('Invalid benchmark case')
    item = 'K'
    source_quantity = et['quantity'] if et['quantity'] is not None else '—'
    quantities = [x['quantity'] for x in ppu]
    et_line = f'ET | código {item} | quantidade: {source_quantity} | unidade: {et["unit"]}'
    ppu_lines = [f'PPU | código {item} | quantidade: {q} | unidade: {et["unit"]}' for q in quantities]
    if split == 'train':
        lines = ([et_line, *ppu_lines] if scenario % 2 else [*ppu_lines, et_line])
    else:
        lines = [f'{item} ({et["unit"]}): {q} na folha PPU.' for q in quantities]
        lines.append(f'No registro da ET: {item} ({et["unit"]}), total {source_quantity}.')
    prompt = '\n'.join([f'Conferência de {et["service"]}.', *lines, 'Qual é a orientação técnica?', 'Resposta:'])
    return et['service'], GROUPS.index(group), prompt


def collect(seed, split, count):
    rows = defaultdict(list)
    for scenario in range(seed, seed + 3000):
        family, action, prompt = observed(scenario, GROUPS[0], split)
        if len(rows[family]) >= count * len(GROUPS):
            continue
        episode = [(action, prompt)] + [observed(scenario, group, split)[1:] for group in GROUPS[1:]]
        rows[family].extend(episode)
        if (len(rows) == len(FAMILIES[split])
                and all(len(items) == count * len(GROUPS) for items in rows.values())):
            return dict(rows)
    raise ValueError(f'Incomplete family coverage in {split}')


@torch.no_grad()
def encode(model, families, device, batch_size=8):
    result = {}
    for family, examples in sorted(families.items()):
        rows = []
        for start in range(0, len(examples), batch_size):
            piece = examples[start:start+batch_size]
            x, y = tensors([(prompt, 'X') for _, prompt in piece], device)
            hidden = model.embedding(x)
            for block in model.blocks:
                hidden = block(hidden)
            hidden = model.norm(hidden)
            for i, (action, _) in enumerate(piece):
                index = int(y[i].ne(-100).nonzero()[0])
                vector = torch.cat((hidden[i, :index+1].mean(0), hidden[i, index]))
                rows.append((F.normalize(vector, dim=0).cpu(), action))
        result[family] = rows
    return result


def tensorize(rows):
    features, labels = zip(*rows)
    return torch.stack(features), torch.tensor(labels, dtype=torch.long)


def gradient(model, batch):
    x, y = batch
    return torch.autograd.grad(F.cross_entropy(model(x), y), tuple(model.parameters()))


@torch.no_grad()
def step_params(model, gradient_values, lr):
    for weight, grad in zip(model.parameters(), gradient_values):
        weight.sub_(lr * grad)


def update(model, batch, lr=0.6):
    step_params(model, gradient(model, batch), lr)


def plan(families, seed, rounds, *, ways=len(GROUPS)):
    rng = random.Random(seed)
    result = []
    for _ in range(rounds):
        tasks = []
        for family in rng.sample(sorted(families), 2):
            items = families[family]
            # Full scenarios keep each support/query balanced across actions.
            a, b = rng.sample(range(len(items) // ways), 2)
            tasks.append((tensorize(items[a * ways:(a + 1) * ways]), tensorize(items[b * ways:(b + 1) * ways])))
        result.append(tasks)
    return result


def train(families, seed, rounds, *, ways=len(GROUPS)):
    torch.manual_seed(seed)
    dimension = next(iter(families.values()))[0][0].numel()
    seq = nn.Linear(dimension, ways)
    reptile, maml = deepcopy(seq), deepcopy(seq)
    for tasks in plan(families, seed, rounds, ways=ways):
        conditional, meta_gradients = [], []
        for support, query in tasks:
            update(seq, support)
            update(seq, query)
            clone = deepcopy(reptile)
            update(clone, support)
            update(clone, query)
            conditional.append(clone)
            fast = deepcopy(maml)
            update(fast, support)
            meta_gradients.append(gradient(fast, query))
        with torch.no_grad():
            for param, choices in zip(reptile.parameters(), zip(*(m.parameters() for m in conditional))):
                param.lerp_(torch.stack(choices).mean(0), 0.8)
        step_params(maml, [torch.stack(v).mean(0) for v in zip(*meta_gradients)], 0.6)
    return {'sequential':seq, 'reptile':reptile, 'fomaml':maml}


def evaluate(method, families):
    results = {}
    for family, items in families.items():
        x, y = tensorize(items[8:])
        candidate = deepcopy(method)
        curve = {}
        with torch.no_grad():
            curve['0'] = int((candidate(x).argmax(1) == y).sum())
        for i in range(0,8,2):
            update(candidate,tensorize(items[i:i+2]),lr=0.35)
            if i+2 in (2,4,8):
                with torch.no_grad():
                    curve[str(i+2)] = int((candidate(x).argmax(1) == y).sum())
        results[family] = {'query_size':len(y),'scores':curve}
    return results


def run(parent, adapter, output, *, scenes, rounds, device):
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent,adapter)).requires_grad_(False).to(device)
    train_rows = encode(model,collect(801000,'train',scenes),device)
    print('RAW TRAIN FEATURES',sum(map(len,train_rows.values())),flush=True)
    validation = encode(model,collect(901000,'validation',4),device)
    reserved = encode(model,collect(1001000,'test',6),device)
    result = {'base_sha256':file_hash(parent),'adapter_sha256':file_hash(adapter),'scenes_per_family':scenes,
              'device':device,'observations':sum(map(len,train_rows.values())),
              'train_support_and_query_backward_budget':rounds*4,
              'scope':'Four actions from raw fictional fields without supplying the audit action.',
              'seeds':[]}
    for seed in (117, 149, 181):
        outcomes = {}
        for name, trained in train(train_rows,seed,rounds).items():
            outcomes[name] = {'validation':evaluate(trained,validation),'reserved':evaluate(trained,reserved)}
            measures=outcomes[name]['reserved']
            print(seed,name,[sum(row['scores'][dose] for row in measures.values()) for dose in ('0','2','4','8')],
                  sum(row['query_size'] for row in measures.values()),flush=True)
        result['seeds'].append({'seed':seed,'arms':outcomes})
        write_report(output/'report.json',result)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('parent','adapter','output'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--scenes',type=int,default=4)
    parser.add_argument('--rounds',type=int,default=100)
    parser.add_argument('--device',choices=('cpu','cuda'),default='cpu')
    args=parser.parse_args()
    if args.scenes < 2 or args.rounds < 1:
        parser.error('Use at least two training scenarios per family and one round')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent,args.adapter,args.output,scenes=args.scenes,rounds=args.rounds,device=args.device)

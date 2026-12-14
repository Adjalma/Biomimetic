"""Evaluate isolated procedure memory against a parameter-matched pooled control."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path
import random
import time

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_memory import ProcedureMemory
from kuma_native.procedure_planning import PROCEDURE_WORDING, plan_audit
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import FINDING_TEXT, action_update, cache, loss_on_query, train
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import old_answers, restore, state
from tools.train_procedure_staircase import VARIANTS, exercise, write_report


GROUPS = (0, 1, 2, 3, 4, 7, 8)
TASKS = tuple(product(GROUPS, repeat=2))
VALIDATE = (3, 7)
RESERVED = ((0, 7), (3, 1), (2, 4), (8, 3))
TRAIN = tuple(pair for pair in TASKS if pair not in RESERVED and pair != VALIDATE)
SEED = 89223


@dataclass(frozen=True)
class CompoundExample:
    groups: tuple
    family: str
    prompt: str
    target: str
    items: tuple
    document: dict


def refs(pair):
    families = (PROCEDURE_WORDING[VARIANTS[group][0]] for group in pair)
    return tuple(a + ' ' + b.replace('[I]', '[J]') for a, b in product(*families))


def collection(start, pairs, examples_per_pair, split):
    rows = []
    for index, pair in enumerate(pairs):
        references = refs(pair)
        for offset in range(examples_per_pair):
            scenario = start + index * examples_per_pair + offset
            all_rows = [exercise(scenario*10+group, split, scenario=scenario) for group in pair]
            et, ppu, measurement, ids = [], [], [], []
            for i, row in enumerate(all_rows):
                identifier = str(scenario*10 + i + 1)
                ids.append(identifier)
                for name, dest in (('et_items', et), ('ppu', ppu), ('measurement', measurement)):
                    dest.extend({**field, 'item': identifier} for field in row.source[name])
            plans, review = plan_audit(et, ppu, measurement)
            expected = {(identifier, VARIANTS[group][0]) for identifier, group in zip(ids, pair)}
            if review or {(p.item, p.code) for p in plans} != expected:
                raise ValueError(f'Compound scenario {scenario} is inconsistent')
            family = et[0]['service']
            wording = offset % 2 if split == 'train' else 2
            first, second = (FINDING_TEXT[group][wording] for group in pair)
            prompt = (f'Kuma, explique a revisão técnica em duas orientações. Contexto: {family}.\n'
                      f'Achado verificado do item [I]: {first}.\n'
                      f'Achado verificado do item [J]: {second}.\n'
                      'Explique o próximo passo de cada item.\nResposta:')
            document = {'et_items': et, 'ppu': ppu, 'measurement': measurement}
            rows.append(CompoundExample(pair, family, prompt, references[offset % len(references)], tuple(ids), document))
    return rows


def make_plan(rows, features, rounds):
    by_kind = defaultdict(list)
    for row, feature in zip(rows, features):
        by_kind[row.groups].append(feature)
    rng = random.Random(SEED)
    return [[[(pair, rng.sample(by_kind[pair], min(4, len(by_kind[pair])))) for _ in range(3)]
             for pair in rng.sample(list(by_kind), 2)] for _ in range(rounds)]


def holdout(rows, features):
    grouped = defaultdict(list)
    for row, state_and_target in zip(rows, features):
        grouped[row.groups].append((row,state_and_target))
    return [(kind, items[:8], items[8:]) for kind, items in grouped.items()]


@torch.inference_mode()
def draft(model, branch, row):
    device = model.embedding.weight.device.type
    with torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
        if branch is None:
            raw = model.generate(row.prompt, 245)
        else:
            with branch.activate(row.groups):
                raw = model.generate(row.prompt, 245)
    accepted = None
    if raw.strip().casefold() in {v.casefold() for v in refs(row.groups)}:
        accepted = render_reply(raw.strip(), dict(zip(('I','J'),row.items)))
    return {'items': row.items, 'valid': accepted is not None, 'answer': accepted, 'draft': raw}


def measure(model, branch, tasks, device):
    params = [p for p in branch.parameters() if p.requires_grad]
    initial = state(params)
    records = []
    for pair, support, query in tasks:
        restore(params, initial)
        lookup = [(pair, h) for _, h in query]
        curve = {'0': loss_on_query(branch, model, lookup, device)}
        optimizer = torch.optim.AdamW(params, lr=0.0008)
        for index, (_, h) in enumerate(support, 1):
            action_update(branch, model, optimizer, (pair, [h]), device)
            if index in (2, 4, 8):
                curve[str(index)] = loss_on_query(branch, model, lookup, device)
        records.append({'pair': pair, 'curve': curve,
                        'replies': [draft(model, branch, row) for row, _ in query]})
    restore(params, initial)
    return records


def hits(records):
    return sum(row['valid'] for r in records for row in r['replies'])


def run(parent, adapter, output, *, device, size, rounds, queries):
    output.mkdir(parents=True)
    torch.manual_seed(SEED)
    started = time.monotonic()
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device)
    norm = model.norm
    train_rows = collection(501000, TRAIN, size, 'train')
    valid = collection(601000, (VALIDATE,), 8+queries, 'validation')
    test = collection(701000, RESERVED, 8+queries, 'test')
    plan = make_plan(train_rows, cache(model, train_rows, device), rounds)
    validation = holdout(valid, cache(model, valid, device))
    reserved = holdout(test, cache(model, test, device))
    report = {'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter), 'device': device,
              'examples': len(train_rows), 'per_arm_updates': 6*rounds, 'reserved_pairs': RESERVED,
              'scope': 'Two verified actions and two aligned item references in fictional PPU documents.',
              'arms': {}}
    old = old_answers(model)
    report['base_reserved'] = [draft(model, None, row) for _, _, query in reserved for row, _ in query]
    write_report(output/'report.json', report)
    for title, attention in (('pooled', False), ('attention', True)):
        torch.manual_seed(SEED)
        branch = ProcedureMemory(norm, model.cfg.width, 96, len(VARIANTS), attention=attention).to(device)
        model.norm = branch
        params = [p for p in branch.parameters() if p.requires_grad]
        original = state(params)
        for method in ('sequential','reptile'):
            restore(params, original)
            history = train(branch, model, plan, device, meta=method == 'reptile')
            name = f'{title}_{method}'
            result = {'training_loss': history[-1], 'params': sum(p.numel() for p in params),
                      'validation': measure(model, branch, validation, device)}
            report['arms'][name] = result
            torch.save({'state': branch.state_dict(), 'rank': 96, 'attention': attention,
                        'base_sha256': report['base_sha256'], 'adapter_sha256': report['adapter_sha256'],
                        'method': method}, output/f'{name}.pt')
            print('VALIDATION', name, hits(result['validation']), flush=True)
            write_report(output/'report.json', report)
    def validation_score(arm):
        vals = report['arms'][arm]['validation']
        return hits(vals), -sum(r['curve']['8'] for r in vals)
    report['validation_leaders'] = [max((f'{shape}_sequential', f'{shape}_reptile'), key=validation_score)
                                    for shape in ('pooled','attention')]
    for name, arm in report['arms'].items():
        saved = torch.load(output/f'{name}.pt', map_location=device, weights_only=True)
        branch = ProcedureMemory(norm, model.cfg.width, saved['rank'], len(VARIANTS), attention=saved['attention']).to(device)
        branch.load_state_dict(saved['state'], strict=True)
        model.norm = branch
        arm['reserved'] = measure(model, branch, reserved, device)
        print('RESERVED', name, hits(arm['reserved']), len(reserved)*queries, flush=True)
        write_report(output/'report.json', report)
    now = old_answers(model)
    report['identical_old'] = all(r['draft'] == now[q]['draft'] for q, r in old.items())
    report['old_answer_count'] = len(old)
    report['seconds'] = round(time.monotonic()-started,2)
    write_report(output/'report.json', report)
    print('COMPLETE',report['identical_old'],report['seconds'],flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--device',choices=('cuda','cpu'),default='cuda')
    parser.add_argument('--size',type=int,default=24)
    parser.add_argument('--rounds',type=int,default=140)
    parser.add_argument('--queries',type=int,default=3)
    args=parser.parse_args()
    if min(args.size,args.rounds,args.queries)<1:
        parser.error('Positive budgets required')
    torch.set_num_threads(2 if args.device == 'cuda' else 4)
    run(args.parent,args.adapter,args.output,device=args.device,size=args.size,rounds=args.rounds,queries=args.queries)

"""Compare localized expert splitting and Reptile on the genuine 198M decoder."""
import argparse
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
import random
import time

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_decoder_meta import old_answers, restore, state
from tools.train_procedure_staircase import FAMILIES, VARIANTS, checked, exercise, write_report

SEED = 55601
ROUTES = {'shared': (0,) * 10, 'split': (0, 0, 1, 2, 3, 3, 3, 0, 1, 2)}
FINDING_TEXT = (
    ('Os dados da planilha conferem com o escopo e com a medição',
     'A comparação confirma o quantitativo e a evidência da linha',
     'O item e a evidência concordam nos registros consultados'),
    ('O documento de origem não informa a quantidade', 'Ainda falta o quantitativo autorizado na ET',
     'O total registrado na PPU não tem confirmação na especificação'),
    ('A planilha e a especificação lançam unidades diferentes', 'A unidade usada na PPU está incompatível com a ET',
     'O item usa uma unidade na fonte e outra na planilha'),
    ('O identificador aparece duas vezes na planilha', 'Há duas linhas da PPU usando o mesmo código',
     'A conferência encontrou um lançamento em dobro com o mesmo identificador'),
    ('O comprovante apresentado não atende à forma de aceite especificada',
     'A evidência exigida para o recebimento ainda não foi comprovada',
     'O registro anexado difere daquele exigido para aceitar a medição'),
    ('A documentação não sustenta a norma citada', 'A referência normativa não apareceu na fonte verificada',
     'A norma alegada ficou sem confirmação documental'),
    ('A planilha técnica contém um preço preenchido', 'Um valor financeiro foi lançado no quadro técnico',
     'O campo monetário foi preenchido no item técnico'),
    ('Os números confirmados na fonte e na planilha não coincidem', 'O quantitativo lançado diverge do publicado',
     'Os documentos trazem dois totais explícitos para o mesmo item'),
    ('O registro de medição usa unidade diferente da especificada',
     'A unidade para medir o resultado diverge da unidade da ET',
     'A unidade reportada na medição não é a unidade de referência'),
    ('O serviço lançado não possui correspondência na especificação', 'A linha da planilha está fora do escopo descrito',
     'O item aparece na PPU sem vínculo com a ET'),
)


def samples(start, scenarios, split):
    result = []
    for i in range(scenarios):
        for group, variant in enumerate(VARIANTS):
            counter = start + i
            row = exercise(counter * len(VARIANTS) + group, split, scenario=counter)
            alternate = i % 2
            wording = FINDING_TEXT[group][(alternate if split == 'train' else 2)]
            target = variant[3][alternate] if split == 'train' else variant[3][0]
            result.append(replace(row, prompt=row.prompt.replace(variant[1], wording, 1), target=target))
    return result


@torch.no_grad()
def cache(model, rows, device):
    """Read immutable hidden states at target positions from a GPU backbone."""
    features = []
    for start in range(0, len(rows), 16):
        x, y = tensors([(row.prompt, row.target) for row in rows[start:start+16]], device)
        with torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
            h = model.embedding(x)
            for block in model.blocks:
                h = block(h)
        h, y = h.to(device='cpu', dtype=torch.float16), y.cpu()
        features.extend((row[labels.ne(-100)], labels[labels.ne(-100)]) for row, labels in zip(h, y))
        if (start // 16 + 1) % 50 == 0:
            print('CACHE', min(start + 16, len(rows)), len(rows), flush=True)
    return features


def service(row):
    return row.source['et_items'][0]['service']


def pack(entries, device):
    features, labels = zip(*entries)
    return torch.cat(features).to(device=device, dtype=torch.float32), torch.cat(labels).to(device=device)


def action_update(branch, model, optimizer, items, device):
    group, rows = items
    h, y = pack(rows, device)
    optimizer.zero_grad(set_to_none=True)
    logits = model.output(branch.features(h, group))
    loss = F.cross_entropy(logits, y)
    if not torch.isfinite(loss):
        raise ValueError('Non-finite loss on procedural writing')
    loss.backward()
    torch.nn.utils.clip_grad_norm_(branch.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()
    return float(loss.detach())


def schedules(rows, encoded, rounds):
    rng = random.Random(SEED)
    by_family = defaultdict(lambda: defaultdict(list))
    for row, item in zip(rows, encoded):
        by_family[service(row)][row.group].append(item)
    families = sorted(by_family)
    return [[[(group, rng.choices(by_family[family][group], k=6))
              for group in rng.sample(list(by_family[family]), 3)]
             for family in rng.sample(families, 2)]
            for _ in range(rounds)]


def train(branch, model, schedule, device, *, meta):
    parameters = [p for p in branch.parameters() if p.requires_grad]
    losses = []
    for round_plan in schedule:
        anchor = state(parameters) if meta else None
        endpoints = []
        for episode in round_plan:
            if meta:
                restore(parameters, anchor)
            optimizer = torch.optim.AdamW(parameters, lr=0.0015)
            for item in episode:
                losses.append(action_update(branch, model, optimizer, item, device))
            if meta:
                endpoints.append(state(parameters))
        if meta:
            restore(parameters, [w.lerp(torch.stack(v).mean(0), 0.7)
                                 for w, v in zip(anchor, zip(*endpoints))])
    return losses


def choose_action(train_rows, encoded, device):
    x = torch.stack([h[0] for h, _ in encoded]).to(device=device, dtype=torch.float32)
    y = torch.tensor([row.group for row in train_rows], device=device)
    classifier = nn.Linear(x.shape[-1], len(VARIANTS), device=device)
    optimizer = torch.optim.AdamW(classifier.parameters(), lr=0.003)
    rng = torch.Generator().manual_seed(SEED)
    for _ in range(250):
        ids = torch.randint(len(x), (192,), generator=rng).to(device)
        optimizer.zero_grad(set_to_none=True)
        F.cross_entropy(classifier(x[ids]), y[ids]).backward()
        optimizer.step()
    return classifier.eval()


@torch.no_grad()
def loss_on_query(branch, model, query, device):
    losses = []
    for group, features in query:
        h, y = pack([features], device)
        losses.append(float(F.cross_entropy(model.output(branch.features(h, group)), y)))
    return sum(losses) / len(losses)


@torch.inference_mode()
def reply(model, branch, row, group):
    device = model.embedding.weight.device.type
    with torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
        if branch is None:
            raw = model.generate(row.prompt, 145)
        else:
            with branch.activate(group):
                raw = model.generate(row.prompt, 145)
    return score_draft(row, group, raw)


def score_draft(row, group, raw):
    correct, rendered = checked(row, raw)
    return {'item': row.item, 'expected_group': row.group, 'given_group': group, 'correct': correct,
            'draft': raw, 'accepted': rendered if correct else None}


@torch.inference_mode()
def reply_batches(model, branch, rows, groups):
    device = model.embedding.weight.device.type
    records = []
    for start in range(0, len(rows), 4):
        selected = rows[start:start + 4]
        actions = groups[start:start + 4]
        activation = branch.activate_batch(actions) if branch is not None else nullcontext()
        with activation, torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
            drafts = model.generate_many([row.prompt for row in selected], 145)
        records.extend(score_draft(row, group, raw) for row, group, raw in zip(selected, actions, drafts))
    return records


def rate(rows):
    return sum(x['correct'] for x in rows)


def make_episodes(rows, encoded, *, max_families):
    grouped = defaultdict(list)
    for row, features in zip(rows, encoded):
        grouped[service(row)].append((row, features))
    tasks = []
    group_count = len(VARIANTS)
    for family, items in sorted(grouped.items()):
        support_pool = {row.group: (row, features) for row, features in items[:group_count]}
        first_supported = {row.item for row, _ in support_pool.values()}
        query_pool = {}
        for row, features in items[group_count:]:
            if row.item not in first_supported:
                query_pool.setdefault(row.group, (row, features))
        if len(support_pool) != group_count or len(query_pool) != group_count:
            continue
        support = [(group, [support_pool[group][1]]) for group in range(8)]
        query = [query_pool[group] for group in range(group_count)]
        tasks.append((family, support, query))
        if len(tasks) == max_families:
            return tasks
    raise ValueError(f'Only {len(tasks)} of {max_families} families have disjoint support and query cases')


def score_episode(branch, model, chooser, task, device, *, write_both):
    family, support, query = task
    parameters = [p for p in branch.parameters() if p.requires_grad]
    original = state(parameters)
    query_features = [(row.group, h) for row, h in query]
    record = {'family': family, 'loss_at_support_count': {'0': loss_on_query(branch, model, query_features, device)}}
    opt = torch.optim.AdamW(parameters, lr=0.0008)
    try:
        for i, item in enumerate(support, 1):
            action_update(branch, model, opt, item, device)
            if i in (2, 4, 8):
                record['loss_at_support_count'][str(i)] = loss_on_query(branch, model, query_features, device)
        rows = [row for row, _ in query]
        record['verified_action'] = reply_batches(model, branch, rows, [row.group for row in rows])
        if write_both:
            with torch.no_grad():
                picked = [int(chooser(h[0].to(device=device, dtype=torch.float32)).argmax()) for _, (h, _) in query]
            record['learned_action'] = reply_batches(model, branch, rows, picked)
    finally:
        restore(parameters, original)
    return record


def run(parent, adapter, output, *, device='cuda', scenes=240, rounds=90, eval_scenes=36):
    output.mkdir(parents=True)
    torch.manual_seed(SEED)
    started = time.monotonic()
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    original_norm = model.norm
    train_rows = samples(200000, scenes, 'train')
    validation_rows = samples(300000, eval_scenes, 'validation')
    test_rows = samples(400000, eval_scenes, 'test')
    print('DEVICE', device, torch.cuda.get_device_name() if device == 'cuda' else '',
          'TRAIN', len(train_rows), flush=True)
    recent = cache(model, train_rows, device)
    validation = make_episodes(validation_rows, cache(model, validation_rows, device), max_families=1)
    test = make_episodes(test_rows, cache(model, test_rows, device), max_families=2)
    chooser = choose_action(train_rows, recent, device)
    plan = schedules(train_rows, recent, rounds)
    initial_old = old_answers(model)
    report = {'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter), 'device': device,
              'train_count': len(train_rows), 'updates_per_arm': 6 * rounds,
              'train_families': list(FAMILIES['train']), 'validation_families': [row[0] for row in validation],
              'reserved_families': [row[0] for row in test], 'arms': {}, 'scope': 'Fictional ET/PPU audit reply research.',
              'old_reference': initial_old, 'evaluation_decoding': 'batched_greedy'}
    write_report(output/'report.json', report)
    torch.save(chooser.state_dict(), output/'action-selector.pt')
    for shape, routes in ROUTES.items():
        torch.manual_seed(SEED)
        branch = ConditionedProcedure(original_norm, model.cfg.width, 128, routes).to(device)
        model.norm = branch
        parameters = [p for p in branch.parameters() if p.requires_grad]
        initial = state(parameters)
        for method in ('sequential', 'reptile'):
            name = f'{shape}_{method}'
            restore(parameters, initial)
            history = train(branch, model, plan, device, meta=method == 'reptile')
            measured = [score_episode(branch, model, chooser, task, device, write_both=False)
                        for task in validation]
            report['arms'][name] = {'routes': routes, 'trainable_parameters': sum(p.numel() for p in parameters),
                                    'validation': measured, 'loss_end': history[-1]}
            torch.save({'state': branch.state_dict(), 'routes': routes, 'rank': 128, 'method': method,
                        'base_sha256': report['base_sha256'], 'adapter_sha256': report['adapter_sha256']},
                       output/f'{name}.pt')
            print('VALIDATION', name, [rate(r['verified_action']) for r in measured],
                  [r['loss_at_support_count'] for r in measured], flush=True)
            write_report(output/'report.json', report)
    def validation_order(name):
        records = report['arms'][name]['validation']
        return sum(rate(v['verified_action']) for v in records), -sum(v['loss_at_support_count']['8'] for v in records)
    leaders = [max((f'{shape}_sequential', f'{shape}_reptile'), key=validation_order) for shape in ROUTES]
    report['validation_leaders'] = leaders
    base_rows = [row for _, _, data in test for row, _ in data]
    report['base_reserved'] = reply_batches(model, None, base_rows, [None] * len(base_rows))
    for name, entry in report['arms'].items():
        saved = torch.load(output/f'{name}.pt', map_location=device, weights_only=True)
        branch = ConditionedProcedure(original_norm, model.cfg.width, saved['rank'], saved['routes']).to(device)
        branch.load_state_dict(saved['state'], strict=True)
        model.norm = branch
        entry['reserved'] = [score_episode(branch, model, chooser, task, device, write_both=name in leaders)
                             for task in test]
        print('RESERVED', name, [rate(r['verified_action']) for r in entry['reserved']],
              [rate(r.get('learned_action', [])) for r in entry['reserved']], flush=True)
        write_report(output/'report.json', report)
    after = old_answers(model)
    report['old_identical'] = all(after[q]['draft'] == v['draft'] for q, v in initial_old.items())
    report['old_answers'] = after
    report['seconds'] = round(time.monotonic() - started, 2)
    write_report(output/'report.json', report)
    print('COMPLETE', report['old_identical'], report['seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--scenes', type=int, default=240)
    parser.add_argument('--rounds', type=int, default=90)
    parser.add_argument('--eval-scenes', type=int, default=36)
    args = parser.parse_args()
    if min(args.scenes, args.rounds, args.eval_scenes) < 1:
        parser.error('Positive budgets required')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.output, device=args.device, scenes=args.scenes,
        rounds=args.rounds, eval_scenes=args.eval_scenes)

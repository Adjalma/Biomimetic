"""Comparação Reptile/SGD com os mesmos minibatches; sem promoção automática."""
import copy
from dataclasses import asdict
import json
import math
from pathlib import Path
import time

import numpy as np
import torch

from .continuation import (CyclePlan, choose, deadline_check, language_batch,
                           load_parent, measure, update, validation_tasks)
from .data import batch, read_examples
from .long_training import file_hash


def paired_round(meta, conventional, groups, tokens, plan, device, seed, deadline):
    """SGD sequencial versus clones Reptile; mesma ordem, LR e exemplos.

    Ambos usam SGD interno sem momentum. A consolidação externa é a diferença
    experimental. Minibatches são construídos uma vez, compartilhados pelos braços.
    """
    if meta.cfg != conventional.cfg:
        raise ValueError('Arquiteturas diferentes invalidam esta comparação')
    rng = torch.Generator().manual_seed(seed)
    families = sorted(groups)
    if len(families) < 2 or any(not rows for rows in groups.values()):
        raise ValueError('Replay exige ao menos duas famílias não vazias')
    selected = torch.randperm(len(families), generator=rng)[:plan.tasks_per_round].tolist()
    control = copy.deepcopy(conventional).cpu()
    deltas = {k: torch.zeros_like(v) for k, v in meta.state_dict().items()}
    counts = {arm: dict(task=0, replay=0, language=0) for arm in ('reptile', 'sgd')}
    schedule = []
    for index in selected:
        family = families[index]
        memory = [e for f, rows in groups.items() if f != family for e in rows]
        batches = []
        for step in range(plan.inner_steps):
            kind = ('task', 'replay', 'language')[step % 3]
            if kind == 'language':
                x, y = language_batch(tokens, plan, rng, 'cpu')
                ids = []
            else:
                rows = choose(groups[family] if kind == 'task' else memory, plan.batch_size, rng)
                ids = [e.id for e in rows]
                x, y = batch(rows, meta.cfg.context, torch.device('cpu'))
            batches.append((kind, x, y))
            schedule.append({'family': family, 'kind': kind, 'example_ids': ids})
        # Sequential GPU residency: only one trainable copy at a time.
        for arm in ('reptile', 'sgd'):
            fast = copy.deepcopy(meta).to(device) if arm == 'reptile' else control.to(device)
            fast.gradient_checkpointing = True
            opt = torch.optim.SGD(fast.parameters(), lr=plan.inner_lr)
            scaler = torch.amp.GradScaler('cuda', enabled=device == 'cuda')
            for kind, x, y in batches:
                deadline_check(deadline)
                counts[arm][kind] += update(fast, x.to(device), y.to(device), opt, scaler, device)
            if arm == 'reptile':
                with torch.no_grad():
                    for k, value in fast.state_dict().items():
                        deltas[k].add_((value.cpu() - meta.state_dict()[k]) / len(selected))
            else:
                control = fast.cpu()
            del fast, opt, scaler
    candidate = copy.deepcopy(meta).cpu()
    with torch.no_grad():
        for k, value in candidate.state_dict().items():
            value.add_(deltas[k], alpha=plan.meta_lr)
            if not torch.isfinite(value).all():
                raise ValueError('Pesos não finitos')
    return candidate, control, {'updates': counts, 'schedule': schedule,
                               'equal_successful_updates': counts['reptile'] == counts['sgd']}


def run(parent, dataset, source_root, language_root, output, *, plan=CyclePlan(),
        device='cuda', rounds=5, max_seconds=3600):
    if device not in ('cpu', 'cuda') or rounds < 1 or not math.isfinite(max_seconds) or max_seconds <= 0:
        raise ValueError('Orçamento ou dispositivo inválido')
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA indisponível; não há fallback')
    examples = read_examples(dataset, source_root, allow_synthetic=True)
    if any(e.split == 'test' for e in examples):
        raise ValueError('Teste reservado proibido na comparação de estratégias')
    tasks = validation_tasks(examples)
    groups = {f: [e for e in examples if e.family == f and e.split == 'train' and e.role == 'support']
              for f in sorted({e.family for e in examples if e.split == 'train'})}
    manifest = json.loads((language_root / 'manifest.json').read_text())
    for name in ('train.bin', 'validation.bin', 'sources.jsonl'):
        if file_hash(language_root / name) != manifest['files'][name]:
            raise ValueError('Corpus alterado')
    tokens = {s: np.memmap(language_root / (s + '.bin'), dtype='<u2', mode='r')
              for s in ('train', 'validation')}
    base = load_parent(parent)
    if plan.language_context > base.cfg.context or any(len(t) <= plan.language_context for t in tokens.values()):
        raise ValueError('Contexto incompatível com corpus/modelo')
    for e in examples:
        if len(e.prompt.encode()) + len(e.target.encode()) + 1 > base.cfg.context:
            raise ValueError('Exemplo longo; não truncar')
    torch.manual_seed(plan.seed)
    if device == 'cuda':
        torch.cuda.manual_seed_all(plan.seed)
    output.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    deadline = start + max_seconds
    report = {'parent_sha256': file_hash(parent), 'dataset_sha256': file_hash(dataset),
              'language_manifest_sha256': file_hash(language_root / 'manifest.json'),
              'plan': asdict(plan), 'device': device, 'rounds': [], 'initial': None,
              'test_used': False, 'validation_is_calibration': True,
              'production_ready': False, 'automatically_promoted': False,
              'budget_type': 'equal_minibatches_and_attempted_gradient_updates',
              'wall_clock_equal': False}
    def save():
        report['elapsed_seconds'] = time.monotonic() - start
        temp = output / 'report.tmp'
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        temp.replace(output / 'report.json')
    save()
    meta, control = base, copy.deepcopy(base)
    try:
        report['initial'] = measure(base, tasks, tokens['validation'], plan, device, deadline)
        save()
        for number in range(1, rounds + 1):
            a, b, trace = paired_round(meta, control, groups, tokens['train'], plan, device,
                                        plan.seed + number, deadline)
            scores = {name: measure(model, tasks, tokens['validation'], plan, device, deadline)
                      for name, model in (('reptile', a), ('sgd', b))}
            # Checkpoints of BOTH arms; never overwrite the parent or choose a winner.
            for name, model in (('reptile', a), ('sgd', b)):
                model.save(output / f'{name}-round-{number}.pt',
                           {'parent_sha256': report['parent_sha256'], 'round': number, 'method': name})
            row = {'round': number, **trace, 'scores': scores}
            report['rounds'].append(row)
            meta, control = a, b
            save()
            print(json.dumps({'event': 'paired_checkpoint', 'round': number,
                              'scores': scores, 'equal_successful_updates': trace['equal_successful_updates']}), flush=True)
        report['stopped'] = 'round_budget'
    except TimeoutError:
        report['stopped'] = 'time_budget'
    save()
    return report


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'dataset', 'source-root', 'language-root', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--device', choices=('cuda', 'cpu'), default='cuda')
    p.add_argument('--rounds', type=int, default=5)
    p.add_argument('--seconds', type=float, default=3600)
    args = p.parse_args()
    print(json.dumps(run(args.parent, args.dataset, args.source_root, args.language_root, args.output,
                         device=args.device, rounds=args.rounds, max_seconds=args.seconds), indent=2))

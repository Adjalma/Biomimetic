"""Matched structural growth trial (control vs expanded FFN); research only."""
import copy
from dataclasses import asdict
import json
from pathlib import Path
import time

import numpy as np
import torch

from .continuation import (CyclePlan, choose, deadline_check, decision, language_batch,
                           load_parent, measure, meta_candidate, update, validation_tasks)
from .data import batch, read_examples
from .growth import expand, parameter_count
from .long_training import file_hash


def sequential_candidate(base, groups, tokens, plan, device, rng, deadline):
    """Identical sampler/order to meta_candidate, but sequential SGD."""
    model = copy.deepcopy(base).to(device)
    model.gradient_checkpointing = True
    families = sorted(groups)
    selected = torch.randperm(len(families), generator=rng)[:plan.tasks_per_round].tolist()
    counts = dict(task_updates=0, replay_updates=0, language_updates=0, tasks=len(selected))
    for index in selected:
        current = groups[families[index]]
        memory = [e for f in families if f != families[index] for e in groups[f]]
        opt = torch.optim.SGD(model.parameters(), lr=plan.inner_lr)
        scaler = torch.amp.GradScaler('cuda', enabled=device == 'cuda')
        for step in range(plan.inner_steps):
            deadline_check(deadline)
            kind = ('task', 'replay', 'language')[step % 3]
            if kind == 'language':
                x, y = language_batch(tokens, plan, rng, device)
            else:
                x, y = batch(choose(current if kind == 'task' else memory, plan.batch_size, rng),
                             base.cfg.context, torch.device(device))
            counts[kind + '_updates'] += update(model, x, y, opt, scaler, device)
    return model.cpu(), counts


def run(parent, dataset, source_root, language_root, output, *, strategy, extra_hidden=3584,
        max_parameters=300_000_000, plan=CyclePlan(), rounds=200, max_seconds=32400, device='cuda'):
    """Both arms train under identical data schedule and effective update guard.

    Writes independent checkpoint pairs after completed rounds; no GPS promotion.
    Uses calibration only, never final test. A trial is not proof of specialization.
    """
    if strategy not in ('reptile','sgd') or device not in ('cpu','cuda') or rounds < 1 or max_seconds <= 0:
        raise ValueError('Invalid configuration')
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA required')
    started = time.monotonic(); deadline = started + max_seconds
    examples = read_examples(dataset, source_root, allow_synthetic=True)
    if any(e.split == 'test' for e in examples):
        raise ValueError('Reserved test prohibited')
    tasks = validation_tasks(examples)
    groups = {f: [e for e in examples if e.family == f and e.split == 'train' and e.role == 'support']
              for f in sorted({e.family for e in examples if e.split == 'train'})}
    if len(groups) < 2 or any(not v for v in groups.values()):
        raise ValueError('Replay needs at least two families')
    manifest = json.loads((language_root/'manifest.json').read_text())
    for name in ('train.bin','validation.bin','sources.jsonl'):
        if file_hash(language_root/name) != manifest['files'][name]:
            raise ValueError('Corpus altered')
    language = {s: np.memmap(language_root/(s+'.bin'), dtype='<u2', mode='r') for s in ('train','validation')}
    torch.manual_seed(plan.seed)
    if device == 'cuda': torch.cuda.manual_seed_all(plan.seed)
    control = load_parent(parent)
    larger = expand(control, extra_hidden, max_parameters)
    if plan.language_context > control.cfg.context or any(len(t) <= plan.language_context for t in language.values()):
        raise ValueError('Invalid context')
    output.mkdir(parents=True, exist_ok=False)
    train = meta_candidate if strategy == 'reptile' else sequential_candidate
    report = {'parent_sha256': file_hash(parent), 'dataset_sha256': file_hash(dataset),
              'language_manifest_sha256': file_hash(language_root/'manifest.json'), 'strategy': strategy,
              'plan': asdict(plan), 'control_parameters': parameter_count(control),
              'expanded_parameters': parameter_count(larger), 'rounds': [], 'initial': None,
              'test_used': False, 'production_ready': False, 'automatically_promoted': False,
              'selected': None, 'device': device}
    def save():
        report['elapsed_seconds'] = time.monotonic()-started
        temp = output/'report.tmp'; temp.write_text(json.dumps(report, indent=2)); temp.replace(output/'report.json')
    save()
    try:
        initial = measure(control,tasks,language['validation'],plan,device,deadline)
        report['initial'] = initial; save()
        for n in range(1, rounds+1):
            deadline_check(deadline)
            seed = plan.seed+n
            a, ca = train(control,groups,language['train'],plan,device,torch.Generator().manual_seed(seed),deadline)
            b, cb = train(larger,groups,language['train'],plan,device,torch.Generator().manual_seed(seed),deadline)
            sa = measure(a,tasks,language['validation'],plan,device,deadline)
            sb = measure(b,tasks,language['validation'],plan,device,deadline)
            keys = ('task_updates','replay_updates','language_updates')
            equal = all(ca[k] == cb[k] for k in keys)
            gates = {'expanded_vs_parent': decision(initial,sb,plan.min_gain),
                     'expanded_vs_control': decision(sa,sb,plan.min_gain),
                     'control_vs_parent': decision(initial,sa,plan.min_gain)}
            row = {'round':n,'seed':seed,'control_updates':ca,'expanded_updates':cb,'equal_successful_updates':equal,
                   'scores':{'control':sa,'expanded':sb},'gates':gates,
                   'expanded_eligible': equal and gates['expanded_vs_parent']['accepted'] and gates['expanded_vs_control']['accepted']}
            # Immutable pair for this round until the next pair and report have been saved.
            for label, model in [('control',a),('expanded',b)]:
                model.save(output/f'{label}-{n}.pt',{'round':n,'parent_sha256':report['parent_sha256'],'strategy':strategy})
            report['rounds'].append(row); save()
            # Limit disk usage, keep last matched pair; earlier scores remain auditable.
            if n>1:
                for label in ('control','expanded'):
                    (output/f'{label}-{n-1}.pt').unlink()
            control,larger = a,b
            print(json.dumps(row),flush=True)
            # Unequal skipped updates invalidate future accumulated comparisons.
            if not equal:
                report['stopped']='unequal_updates'; break
        else: report['stopped']='round_budget'
    except TimeoutError:
        report['stopped']='time_budget'
    if report['rounds']:
        last=report['rounds'][-1]
        report['last_pair']={label:f'{label}-{last["round"]}.pt' for label in ('control','expanded')}
        report['selected']='expanded' if last['expanded_eligible'] else ('control' if last['equal_successful_updates'] and last['gates']['control_vs_parent']['accepted'] else 'parent')
    save(); return report

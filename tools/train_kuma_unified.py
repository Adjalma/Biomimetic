"""Train a new FFN band on fictional ET/PPU cases, with replay and matched Reptile."""

import argparse
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_quantity_branching import measure
from tools.build_kuma_unified import draft_weights, quantity_weights, save_checkpoint
from tools.kuma_technical_draft import clauses, unified_draft
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, examples
from tools.train_natural_contract_qa import tensors
from tools.train_procedure_staircase import write_report
from tools.train_quantity_language_diversity import Case as QuantityCase
from tools.validate_kuma_unified import compare, read


TASK_NAMES = ('historic', 'missing', 'independent', 'measurable', 'acceptance_pending')
GROUPS = {NAMES.index(name) for name in TASK_NAMES}
SEED = 633148
LAYOUTS = {
    'train': (
        ('Conferência fictícia em {family}.\nRegistro da equipe:\n{facts}', 'Qual instrução devo deixar para o próximo setor?'),
        ('Sessão de análise de {family}.\n{facts}', 'Transforme o estado constatado em orientação em português.'),
        ('Procedimento técnico de {family}.\n{facts}', 'Como devemos registrar a providência com base nessas fontes?'),
        ('Registro fictício de validação de {family}.\n{facts}', 'Emita orientação para esta etapa de trabalho.'),
    ),
    'validation': (
        ('Relato para revisão técnica do serviço de {family}.\n{facts}', 'Formule a orientação para devolver o processo.'),
        ('Passagem de demanda para {family}.\n{facts}', 'Indique o próximo encaminhamento para a revisão.'),
    ),
    'test': (
        ('Caderno fictício de ocorrências da fiscalização, {family}.\nEstado da evidência: {facts}',
         'O que deve ficar escrito na conclusão desta conferência?'),
        ('Fluxo consolidado de {family}.\n--- registro verificado ---\n{facts}\n--- fim do registro ---',
         'Deixe registrada a providência técnica sustentada pelo estado atual.'),
    ),
}


def make_rows(seed, amount, split):
    rows = []
    for index, row in enumerate(examples(seed, amount, split)):
        if row.group not in GROUPS:
            continue
        title, action = LAYOUTS[split][index % len(LAYOUTS[split])]
        prompt = title.format(family=row.family, facts=row.prompt.splitlines()[1])
        rows.append(replace(row, prompt=f'{prompt}\n{action}\nResposta:'))
    return rows


def make_schedule(train, replay):
    rng = random.Random(SEED)
    episodes = defaultdict(list)
    for row in train:
        episodes[row.family].append(row)
    for episode in episodes.values():
        rng.shuffle(episode)
    names = list(episodes)
    tapes = []
    for index in range(0, max(map(len, episodes.values())), 6):
        rng.shuffle(names)
        for name in names:
            selected = episodes[name][index:index + 6]
            if selected:
                tapes.append(selected + rng.sample(replay, 2))
    return tapes


@torch.no_grad()
def cache(runtime, batches, start, end):
    model = runtime.model
    block = model.blocks[-1]
    weight_in = block.gate.weight[start:end]
    weight_up = block.up.weight[start:end]
    device = model.embedding.weight.device
    buffered = []
    for rows in batches:
        x, y = tensors([(row.prompt, row.target) for row in rows], device)
        supervised = y.ne(-100)
        groups = torch.tensor([row.group for row in rows], device=device)[:, None].expand_as(y)[supervised]
        captured = {}

        def activations(_layer, _inputs, features):
            features = features[supervised]
            captured['input'] = F.silu(F.linear(features, weight_in)) * F.linear(features, weight_up)

        def hidden(_layer, _inputs, features):
            captured['hidden'] = features[supervised]

        with (runtime.model.active('writer'),
              block.ffn_norm.register_forward_hook(activations),
              block.register_forward_hook(hidden)):
            model(x)
        buffered.append((captured['input'].cpu(), captured['hidden'].cpu(), groups.cpu(), y[supervised].cpu()))
    return buffered


def train(runtime, schedule, width, *, meta, rounds):
    model, writer = runtime.model, runtime.writer
    device = model.embedding.weight.device
    weight = nn.Parameter(torch.zeros((model.cfg.width, width), device=device))
    losses = []
    for epoch in range(rounds):
        order = list(range(len(schedule)))
        random.Random(SEED + epoch).shuffle(order)
        for start in range(0, len(order), 4):
            anchor = weight.detach().clone()
            endpoints = []
            for index in order[start:start + 4]:
                if meta:
                    with torch.no_grad():
                        weight.copy_(anchor)
                features, hidden, groups, target = (tensor.to(device) for tensor in schedule[index])
                optimizer = torch.optim.AdamW([weight], lr=0.0005, weight_decay=0.)
                for _ in range(3):
                    optimizer.zero_grad(set_to_none=True)
                    mixed = hidden + F.linear(features[:, :width], weight)
                    loss = 0.
                    for group in groups.unique().tolist():
                        select = groups == group
                        with model.active('writer'):
                            logits = model.output(writer.features(mixed[select], group))
                        loss = loss + F.cross_entropy(logits, target[select], reduction='sum')
                    loss = loss / target.numel()
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_([weight], 1., error_if_nonfinite=True)
                    optimizer.step()
                    losses.append(float(loss.detach()))
                if meta:
                    endpoints.append(weight.detach().clone())
            if meta:
                with torch.no_grad():
                    weight.copy_(anchor.lerp(torch.stack(endpoints).mean(0), 0.7))
    return weight.detach(), {'updates': len(losses), 'trainable_parameters': weight.numel(),
                             'mean_loss': sum(losses) / len(losses)}


def evaluate_arm(runtime, rows, weight, routes):
    if not rows:
        return {}
    band = runtime.model.bands['continued']
    index, (start, stop) = next(iter(band.items()))
    columns = runtime.model.blocks[index].down.weight[:, start:stop]
    with torch.no_grad():
        if torch.count_nonzero(columns):
            raise ValueError('Continued band already used')
        columns[:, :weight.shape[1]].copy_(weight)
    try:
        return runtime.write(rows, evaluate, NAMES, routes=routes)['answers']
    finally:
        with torch.no_grad():
            columns.zero_()


def quantity_check(runtime, previous, profile):
    runtime.metadata['quantities'] = quantity_weights(profile, runtime.metadata)
    runtime.install_quantities()
    root = previous / 'quantidades-transferencia-nova'
    cases_path, proof_path = root / 'cases.json', root / 'verificacao-execucao.json'
    manifest = read(profile)
    if (file_hash(cases_path), file_hash(proof_path)) != (manifest['cases']['sha256'], manifest['proof']['sha256']):
        raise ValueError('Quantity evaluation artifacts changed')
    cases = [QuantityCase(**{key: value for key, value in row.items() if key != 'form'})
             for row in read(cases_path)]
    reference = read(proof_path)
    outputs = runtime.write_quantities(cases, measure)
    correct = sum(row['accepted'] is not None for row in outputs['final'].values())
    return {'same': outputs == {key: reference[key] for key in outputs}, 'cases': len(cases),
            'correct': correct, **outputs}


def draft_check(runtime, previous, profile):
    runtime.metadata['technical_draft'] = draft_weights(profile, runtime.metadata)
    source = previous.parent / 'autonomous-2026-12-12'
    sample = source / 'demo-minuta-input.json'
    reference = source / 'demo-minuta-resultado.json'
    tasks, issues = clauses(read(sample))
    measured = unified_draft(runtime, tasks)
    expected = read(reference)['items']
    summary = lambda rows: {row['item']: {part['group']: (part['technical_valid'], part['text'])
                                         for part in row['parts']} for row in rows}
    return {'same': summary(measured) == summary(expected), 'pending': issues, 'measured': measured,
            'valid_clauses': sum(part['technical_valid'] for row in measured for part in row['parts'])}


def run(args):
    report = {'status': 'running', 'checkpoint': str(args.checkpoint),
              'parent_sha256': file_hash(args.checkpoint), 'device': args.device,
              'gpu': torch.cuda.get_device_name() if args.device == 'cuda' else None, 'arms': {}}
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    report_path = out / 'report.json'
    runtime = UnifiedKuma(args.checkpoint, device=args.device)
    quantity = quantity_check(runtime, args.previous, args.quantity_profile)
    report['quantities'] = quantity
    write_report(report_path, report)
    if not quantity['same']:
        raise ValueError('Quantity archive diverged after transplant')
    print('Quantities', quantity['correct'], quantity['cases'], flush=True)
    if getattr(args, 'draft_profile', None):
        draft = draft_check(runtime, args.previous, args.draft_profile)
        report['draft'] = draft
        write_report(report_path, report)
        if not draft['same']:
            raise ValueError('Technical draft archive diverged after transplant')
        print('Technical draft clauses', draft['valid_clauses'], flush=True)

    width_limit = 2048
    model = runtime.model
    index = len(model.blocks) - 1
    left = max(end for band in model.bands.values() for _, end in band.values())
    limit = left + width_limit
    if limit > model.cfg.hidden or torch.count_nonzero(model.blocks[index].down.weight[:, left:limit]):
        raise ValueError('No unused FFN band remaining')
    model.bands['continued'] = {index: (left, limit)}
    source = args.previous / 'kuma-500m-correcao/cases.json'
    archived = read(source)
    protected = [Case(**row) for row in archived['protected']]
    replay = [Case(**row) for batch in archived['training'] for row in batch]
    train_rows = make_rows(17110000, args.scenes, 'train')
    validation = make_rows(17120000, args.reserve, 'validation')
    test = make_rows(17130000, args.reserve * 2, 'test')
    partitions = (train_rows, replay, protected, validation, test)
    hashes = [{row.prompt for row in part} for part in partitions]
    if (sum(map(len, hashes)) != len(set.union(*hashes))
            or {row.family for row in train_rows} & {row.family for row in test}):
        raise ValueError('Training and evaluation partitions must be disjoint')
    write_report(out / 'cases.json', {name: [asdict(row) for row in rows]
                                     for name, rows in zip(('train', 'replay', 'protected', 'validation', 'test'),
                                                           partitions, strict=True)})
    cases = protected + validation
    routes = dict(runtime.metadata['writer_retry_routes'])
    reference = runtime.write(cases, evaluate, NAMES)['answers']
    report['baseline_validation'] = reference
    report['data'] = {'train':len(train_rows), 'replay_pool':len(replay), 'protected':len(protected),
                      'calibration':len(validation), 'held':len(test)}
    write_report(report_path, report)
    schedule = cache(runtime, make_schedule(train_rows, replay), left, limit)
    print('Cached', len(schedule), 'episodes', flush=True)
    candidates = {}
    for size in (1024, 2048):
        for method in ('sequential', 'reptile'):
            name = f'{method}-{size}'
            weights, stats = train(runtime, schedule, size, meta=method == 'reptile', rounds=args.rounds)
            torch.save(weights.cpu(), out / f'{name}.pt')
            candidates[name] = weights
            retry = routes | {state: 'continued' for state in TASK_NAMES}
            outputs = evaluate_arm(runtime, cases, weights, retry)
            control = compare(reference, outputs, protected)
            gain = compare(reference, outputs, validation)
            report['arms'][name] = {**stats, 'protected': control, 'validation': gain, 'answers': outputs}
            write_report(report_path, report)
            print(name, stats['updates'], gain['archived_correct'], gain['correct'], flush=True)
    acceptable = [name for name, verdict in report['arms'].items()
                  if not verdict['protected']['changes'] and
                  not any(change['expected']['answer'] is not None
                          for change in verdict['validation']['changes'].values()) and
                  verdict['validation']['correct'] > verdict['validation']['archived_correct']]
    selected = max(acceptable, key=lambda name: (report['arms'][name]['validation']['correct'],
                                                -report['arms'][name]['trainable_parameters'])) if acceptable else None
    cases = protected + test
    reference = runtime.write(cases, evaluate, NAMES)['answers']
    report['selection'] = {'calibration': selected}
    if selected:
        weights = candidates[selected]
        selected_routes = routes | {name: 'continued' for name in TASK_NAMES}
        outputs = evaluate_arm(runtime, cases, weights, selected_routes)
        control, prospective = compare(reference, outputs, protected), compare(reference, outputs, test)
        passed = (not control['changes'] and prospective['correct'] > prospective['archived_correct']
                  and not any(change['expected']['answer'] is not None for change in prospective['changes'].values()))
        report['selection'].update(protected=control, test=prospective, promoted_band=passed)
        if passed:
            with torch.no_grad():
                model.blocks[index].down.weight[:, left:left + weights.shape[1]].copy_(weights)
            model.bands['continued'] = {index: (left, left + weights.shape[1])}
            runtime.metadata['writer_retry_routes'] = selected_routes
    else:
        report['selection']['test_baseline_correct'] = sum(reference[row.key]['answer'] is not None for row in test)
    if not report['selection'].get('promoted_band'):
        del model.bands['continued']
    report['status'] = 'saving'
    write_report(report_path, report)
    report['artifact'] = save_checkpoint(model, out / 'kuma-unificada-500m-v2.pt', runtime.metadata)
    report['status'] = 'complete'
    write_report(report_path, report)
    print('Verification and checkpoint saved', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('checkpoint', 'previous', 'quantity_profile', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--scenes', type=int, default=40)
    parser.add_argument('--reserve', type=int, default=12)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--draft-profile', type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    if min(args.threads, args.scenes, args.reserve, args.rounds) < 1:
        parser.error('Training and reserve budgets must be positive')
    torch.set_num_threads(args.threads)
    run(args)


if __name__ == '__main__':
    main()

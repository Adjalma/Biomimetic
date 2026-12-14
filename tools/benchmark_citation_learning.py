"""Measure native citation learning with independent requests and a frozen procedure writer."""
import argparse
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
import random
import time

import torch
from torch.nn import functional as F

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import CUES, WORDING
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import cache, pack
from tools.train_evidence_footing import data
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import FAMILIES, write_report


FOOTERS = {
    0: ('A quantidade e a medição constam na ET [U].', 'Consulte a ET [U] para a quantidade e a medição.'),
    1: ('A PPU [V] informa a quantidade pendente de confirmação.', 'Consulte a PPU [V] para o registro provisório.'),
    3: ('A repetição aparece na PPU [V].', 'Consulte a PPU [V] para conferir a duplicidade.'),
    7: ('Compare o valor da ET [U] com o lançamento da PPU [V].', 'Consulte a ET [U] e a PPU [V] para conferir a divergência.'),
}
REQUESTS = {
    'train': ('Mostre a origem dos dados usados.', 'Inclua uma referência para verificar a conclusão.',
              'Cite a fonte pertinente para a decisão.'),
    'validation': ('Onde a equipe checa a informação?', 'Inclua o registro que a equipe deve consultar.'),
    'test': ('De qual registro saiu esse dado?', 'Aponte os documentos que sustentam a conferência.',
             'Em que fonte devo verificar a orientação?'),
}
OPTIONS = ((0, 0.), (4, .0004), (4, .0012), (8, .0004), (8, .0012))


def collect(start, split, scenes):
    """Keep complete four-action scenarios and disjoint families in each split."""
    blocks = defaultdict(list)
    while any(len(blocks[family]) < scenes for family in FAMILIES[split]):
        source = data(start, 1, split)
        family = source[0].family
        if len(blocks[family]) < scenes:
            blocks[family].append(source)
        start += 1
    return dict(sorted(blocks.items()))


def task(row, split, offset, layout):
    references = {'U': f'fictícia (seção de conferência {offset + 2})',
                  'V': f'fictícia (quadro de revisão {offset + 4})'}
    chosen = {key: references[key] for key in ('U', 'V') if f'[{key}]' in FOOTERS[row.group][0]}
    request = REQUESTS[split][offset % len(REQUESTS[split])]
    title = f'Conferência do item [I] de {row.family}.'
    registry = 'Registro da ET [U]. Registro da PPU [V].'
    finding = CUES[row.group] + '.'
    if split == 'test':
        title = f'O item [I] de {row.family} chegou para revisão.'
        registry = 'Fontes disponíveis para consulta: PPU [V] e ET [U].'
    if layout == 'footer':
        goal = 'Escreva somente a frase de referência documental.'
        values = chosen
    else:
        goal = 'Explique o encaminhamento e escreva a frase de referência documental.'
        values = {**row.values, **chosen}
    prompt = f'{title}\n{finding}\n{registry}\n{request}\n{goal}\nResposta:'
    footer = FOOTERS[row.group][offset % 2]
    target = footer if layout == 'footer' else f'{row.target} {footer}'
    if render_reply(target, values) is None:
        raise ValueError('Citation fixture contains incorrect marker roles')
    return replace(row, prompt=prompt, target=target, values=values)


def encoded(model, cases, split, layout):
    families = {}
    for family, scenes in cases.items():
        rows = [[task(row, split, position, layout) for row in scene] for position, scene in enumerate(scenes)]
        flat = [row for scene in rows for row in scene]
        features = cache(model, flat, 'cpu')
        families[family] = [list(zip(scene, features[index*len(scene):(index+1)*len(scene)]))
                            for index, scene in enumerate(rows)]
    return families


def objective(model, branch, items):
    row, _ = items[0]
    h, y = pack([features for _, features in items], 'cpu')
    predictions = model.output(branch.features(h, row.group))
    return F.cross_entropy(predictions, y), int(predictions.argmax(-1).eq(y).sum()), y.numel()


def update(model, branch, items, optimizer):
    optimizer.zero_grad(set_to_none=True)
    loss, _, _ = objective(model, branch, items)
    if not torch.isfinite(loss):
        raise ValueError('Non-finite citation loss')
    loss.backward()
    torch.nn.utils.clip_grad_norm_(branch.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()


def train(model, branch, samples, rounds, *, meta):
    rng = random.Random(55537)
    parameters = [p for p in branch.parameters() if p.requires_grad]
    for _ in range(rounds):
        initial = state(parameters) if meta else None
        outcomes = []
        for name in rng.sample(sorted(samples), 2):
            if meta:
                restore(parameters, initial)
            batch = rng.sample(samples[name], 4)
            optimizer = torch.optim.AdamW(parameters, lr=.0012)
            for items in zip(*batch):
                update(model, branch, items, optimizer)
            if meta:
                outcomes.append(state(parameters))
        if meta:
            restore(parameters, [w.lerp(torch.stack(values).mean(0), .7)
                                 for w, values in zip(initial, zip(*outcomes))])


def support_update(model, branch, support, choice):
    shots, rate = choice
    if not shots:
        return
    parameters = [p for p in branch.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=rate)
    for items in support[:shots//4]:
        for item in items:
            update(model, branch, [item], optimizer)


@torch.no_grad()
def validation_score(model, branch, collections):
    losses, hits, tokens = 0., 0, 0
    for scene in collections:
        for item in scene:
            loss, hit, length = objective(model, branch, [item])
            losses += float(loss)*length
            hits += hit
            tokens += length
    return (hits/tokens, losses/tokens)


def calibrate(model, branch, families, anchor):
    params = [p for p in branch.parameters() if p.requires_grad]
    anchor_scores = {name: validation_score(model, branch, blocks[2:]) for name, blocks in families.items()}
    tested = []
    for choice in OPTIONS:
        quality, retention = [], []
        for name, blocks in families.items():
            restore(params, anchor)
            support_update(model, branch, blocks[:2], choice)
            quality.append(validation_score(model, branch, blocks[2:]))
            other = [validation_score(model, branch, locked[2:])[0] - anchor_scores[key][0]
                     for key, locked in families.items() if key != name]
            retention.append(min(other))
        tested.append({'shots': choice[0], 'rate': choice[1],
                       'teacher_forced_token_accuracy': sum(q[0] for q in quality)/len(quality),
                       'mean_loss': sum(q[1] for q in quality)/len(quality), 'worst_retention_change': min(retention)})
    restore(params, anchor)
    eligible = [row for row in tested if row['worst_retention_change'] >= -.02]
    chosen = max(eligible, key=lambda row: (row['teacher_forced_token_accuracy'], -row['mean_loss'], -row['shots']))
    return (chosen['shots'], chosen['rate']), tested


@torch.inference_mode()
def generate(model, branch, cases, layout):
    model.norm = branch
    groups = defaultdict(list)
    for case in cases:
        groups[case.group].append(case)
    records = []
    for group, rows in groups.items():
        footers = FOOTERS[group]
        if layout == 'joint':
            allowed = {f'{note} {footer}'.casefold() for note in WORDING[group] for footer in footers}
        else:
            allowed = {entry.casefold() for entry in (footers if layout == 'footer' else WORDING[group])}
        prefix_ok = None if layout == 'original' else exact_reply_prefix(allowed)
        with branch.activate(group):
            for offset in range(0, len(rows), 6):
                batch = rows[offset:offset+6]
                drafts = model.generate_many([row.prompt for row in batch], 170 if layout == 'joint' else 105,
                                             valid_utf8=True, prefix_ok=prefix_ok)
                for row, draft in zip(batch, drafts):
                    selected = draft.strip().casefold()
                    answer = render_reply(draft, row.values) if selected in allowed else None
                    records.append({'item': row.source['et_items'][0]['item'], 'family': row.family, 'group': group,
                                    'draft': draft, 'answer': answer})
    return records


def rows(scenes):
    return [row for scene in scenes for row in scene]


def guidance(held_out, layout):
    return rows([[task(row, 'test', position, layout) for row in scene]
                 for position, scene in enumerate(held_out) if position >= 2])


def attach(drafts, base):
    for note, previous in zip(drafts, base, strict=True):
        if (note['item'], note['group']) != (previous['item'], previous['group']):
            raise ValueError('Unmatched generated citation and original note')
        note['full_answer'] = f"{previous['answer']} {note['answer']}" if previous['answer'] and note['answer'] else None


def totals(by_family, phase):
    cases = [row for values in by_family.values() for row in values[phase]]
    return {'cases': len(cases), 'native': sum(row['answer'] is not None for row in cases),
            'complete_with_original_note': sum(row.get('full_answer', row['answer']) is not None for row in cases)}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    checksums = file_hash(args.parent), file_hash(args.adapter)
    info = json.loads((args.archive/'report.json').read_bytes())
    if checksums != (info['base_sha256'], info['adapter_sha256']):
        raise ValueError('Citation experiment requires matching language and reference weights')
    saved_path = args.archive/'reptile_weighted.pt'
    saved = torch.load(saved_path, weights_only=True, map_location='cpu')
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    stable = ConditionedProcedure(model.norm, model.cfg.width, saved['rank'], saved['routes'])
    stable.load_state_dict(saved['state'], strict=True)
    stable.requires_grad_(False)
    packed = {'train': collect(6190000, 'train', args.train_scenes),
              'validation': collect(6250000, 'validation', 4), 'test': collect(6300000, 'test', 5)}
    report = {'base_sha256': checksums[0], 'adapter_sha256': checksums[1], 'stable_writer_sha256': file_hash(saved_path),
              'scope': 'Fictional ET and PPU locators. Learned writing with verified findings and supplied source roles.',
              'updates_per_arm': 8*args.rounds, 'families': {split: list(names) for split, names in packed.items()},
              'train_cases': sum(len(group)*4 for group in packed['train'].values()), 'arms': {}}
    stable_rows = {name: rows(scenes[2:]) for name, scenes in packed['test'].items()}
    report_path = args.output/'report.json'
    if args.resume:
        prior = json.loads(report_path.read_text())
        if any(prior[key] != report[key] for key in ('base_sha256', 'adapter_sha256', 'stable_writer_sha256',
                                                    'updates_per_arm', 'train_cases', 'families')):
            raise ValueError('Interrupted citation study uses different weights or budgets')
        report = prior
        original = report['original']
    else:
        original = {name: generate(model, stable, cases, 'original') for name, cases in stable_rows.items()}
    report['original'] = original
    report['early_rejection_of_impossible_replies'] = True
    write_report(report_path, report)
    started = time.monotonic()
    for layout in ('footer', 'joint'):
        if all('totals' in report['arms'].get(f'{layout}_{method}', {}) for method in ('sequential', 'reptile')):
            continue
        features = {'test': encoded(model, packed['test'], 'test', layout)}
        for meta in (False, True):
            name = f"{layout}_{'reptile' if meta else 'sequential'}"
            path = args.output/f'{name}.pt'
            result = report['arms'].get(name)
            if result and 'totals' in result:
                continue
            torch.manual_seed(84623)
            branch = ProcedureGrowth(stable, model.cfg.width, args.rank, tuple(FOOTERS)).eval()
            parameters = [p for p in branch.parameters() if p.requires_grad]
            if result is None:
                for split in ('train', 'validation'):
                    if split not in features:
                        features[split] = encoded(model, packed[split], split, layout)
                        print('CITATION FEATURES', layout, split, round(time.monotonic()-started), flush=True)
                train(model, branch, features['train'], args.rounds, meta=meta)
            else:
                if file_hash(path) != result['checkpoint_sha256']:
                    raise ValueError(f'Interrupted checkpoint changed for {name}')
                checkpoint = torch.load(path, weights_only=True, map_location='cpu')
                branch.load_state_dict(checkpoint['state'], strict=True)
            anchor = state(parameters)
            if result is None:
                choice, candidates = calibrate(model, branch, features['validation'], anchor)
                torch.save({'state': branch.state_dict(), 'rank': args.rank, 'layout': layout, 'choice': choice,
                            'base_sha256': checksums[0], 'stable_writer_sha256': report['stable_writer_sha256']}, path)
                result = {'calibration': candidates, 'choice': choice, 'by_family': {},
                          'checkpoint_sha256': file_hash(path), 'trainable': sum(p.numel() for p in parameters)}
                report['arms'][name] = result
                write_report(report_path, report)
            choice = result['choice']
            print('CITATION TRAINED', name, choice, flush=True)
            for family, support_and_query in features['test'].items():
                if family in result['by_family']:
                    continue
                restore(parameters, anchor)
                queries = guidance(packed['test'][family], layout)
                before = generate(model, branch, queries, layout)
                support_update(model, branch, support_and_query[:2], choice)
                after = generate(model, branch, queries, layout) if choice[0] else before
                if layout == 'footer':
                    attach(before, original[family])
                    if after is not before:
                        attach(after, original[family])
                result['by_family'][family] = {'before': before, 'after': after}
                print('CITATION RESERVE', name, family, sum(r['answer'] is not None for r in before),
                      sum(r['answer'] is not None for r in after), len(after), flush=True)
                write_report(report_path, report)
            result['totals'] = {phase: totals(result['by_family'], phase) for phase in ('before', 'after')}
            write_report(report_path, report)
            restore(parameters, anchor)
    retained = {name: generate(model, stable, cases, 'original') for name, cases in stable_rows.items()}
    report['original_identical_after_all_arms'] = original == retained
    report['seconds'] = round(time.monotonic()-started, 2)
    write_report(report_path, report)
    print('CITATION COMPLETE', report['original_identical_after_all_arms'], report['seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'archive', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--rounds', type=int, default=48)
    parser.add_argument('--train-scenes', type=int, default=6)
    parser.add_argument('--rank', type=int, default=32)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if min(args.rounds, args.rank, args.threads) < 1 or args.train_scenes < 4:
        parser.error('Use positive budgets and at least four training scenes per family')
    torch.set_num_threads(args.threads)
    run(args)

"""Train evidence-grounded procedures on 1,536 matched scenarios with varied question layouts."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import random
import time

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import CUES, WORDING
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import ROUTES, action_update, cache
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import GROUPS, old_answers
from tools.train_procedure_staircase import exercise, write_report


FIELD_CUES = {
    0: 'ET e PPU registram [Q]. A medição exige [C].',
    1: 'ET: quantitativo em branco. PPU: [P].',
    3: 'A mesma referência foi lançada em duas linhas, cada uma com [Q].',
    7: 'Quantitativo da ET: [E]. Quantitativo da PPU: [P].',
}


@dataclass(frozen=True)
class Case:
    group: int
    prompt: str
    target: str
    values: dict
    family: str


def examples(start, scenes, split, *, layout):
    result = []
    for index in range(start, start + scenes):
        for group in GROUPS:
            row = exercise(index*10 + group, split, scenario=index)
            source = row.source
            et = source['et_items'][0]
            ppu = source['ppu'][0]
            fields = {'I': row.item}
            if group == 0:
                fields['C'] = et['acceptance']
            if group in (0, 3, 7):
                fields['E' if group == 7 else 'Q'] = f"{et['quantity']} {et['unit']}"
            if group in (1, 7):
                fields['P'] = f"{ppu['quantity']} {ppu['unit']}"
            style = index % 4 if layout == 'mixed' else layout
            subject = et['service']
            local = source['place']
            cue = FIELD_CUES[group]
            texts = (
                f'Kuma, redija uma nota breve de conferência para {subject}.\nItem [I]. {CUES[group]}.',
                f'Ficha de revisão de {subject}. Local {local}.\nLinha [I]\n{cue}\nEscreva um encaminhamento.',
                f'Qual nota fica na PPU técnica de {subject}?\nPara [I], consta o seguinte.\n{CUES[group]}.',
                f'Dados recebidos para revisão em {local}. Serviço {subject}.\nCódigo da linha: [I].\n{cue}',
                f'Solicitação de {subject}\nIdentificação do item: [I]\nDados documentais | {cue}\nQual medida cabe à equipe?',
                f'Precisamos deixar uma observação clara para {subject}. A linha é [I].\n{cue}\nComo você explicaria?',
            )
            target = WORDING[group][(index // 4) % 2]
            if render_reply(target, fields) is None:
                raise ValueError('The scenario does not sustain its reference wording')
            result.append(Case(group, texts[style] + '\nResposta:', target, fields, subject))
    return result


def training_order(rows, encoded, epochs):
    by_group = defaultdict(list)
    for row, features in zip(rows, encoded):
        by_group[row.group].append(features)
    rng = random.Random(6814)
    for _ in range(epochs):
        round_plan = []
        for group, entries in by_group.items():
            shuffled = rng.sample(entries, len(entries))
            round_plan.extend((group, shuffled[start:start + 8]) for start in range(0, len(shuffled), 8))
        rng.shuffle(round_plan)
        yield from round_plan


@torch.inference_mode()
def assess(model, branch, rows):
    by_group = defaultdict(list)
    for row in rows:
        by_group[row.group].append(row)
    records = []
    for group, members in by_group.items():
        with branch.activate(group):
            for start in range(0, len(members), 4):
                batch = members[start:start + 4]
                drafts = model.generate_many([row.prompt for row in batch], 145, valid_utf8=True)
                for row, draft in zip(batch, drafts):
                    bound = render_reply(draft, row.values)
                    exact = bound is not None and draft.strip().casefold() in {s.casefold() for s in WORDING[group]}
                    records.append({'case': row.values['I'], 'group': group, 'family': row.family,
                                    'references_valid': bound is not None, 'technical_valid': exact,
                                    'draft': draft, 'answer': bound if exact else None})
    return records


def run(parent, adapter, output, *, device='cuda', scenes=384, epochs=3):
    output.mkdir(parents=True)
    started = time.monotonic()
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    old = old_answers(model)
    normal = model.norm
    report = {'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter),
              'scope': 'Fictional instruction styles with verified actions and anchored source values.',
              'training_cases_per_arm': scenes*4, 'epochs': epochs, 'device': device, 'arms': {}}
    held_out = {key: examples(6930000, 8, 'test', layout=style)
                for key, style in (('structured', 4), ('conversational', 5))}
    for name, layout in (('canonical_only', 0), ('multiple_layouts', 'mixed')):
        torch.manual_seed(6814)
        training = examples(6910000, scenes, 'train', layout=layout)
        branch = ConditionedProcedure(normal, model.cfg.width, 64, ROUTES['shared']).to(device)
        model.norm = branch
        opt = torch.optim.AdamW((p for p in branch.parameters() if p.requires_grad), lr=0.0015)
        features = cache(model, training, device)
        print('LANGUAGE FEATURES', name, len(training), flush=True)
        steps = 0
        for batch in training_order(training, features, epochs):
            action_update(branch, model, opt, batch, device)
            steps += 1
        torch.save({'state': branch.state_dict(), 'rank': 64, 'routes': ROUTES['shared'],
                    'base_sha256': report['base_sha256'], 'adapter_sha256': report['adapter_sha256']},
                   output/f'{name}.pt')
        payload = {'steps': steps, 'reserved': {}}
        report['arms'][name] = payload
        for key, rows in held_out.items():
            scored = assess(model, branch, rows)
            payload['reserved'][key] = scored
            print('LANGUAGE DIVERSITY', name, key, sum(row['technical_valid'] for row in scored),
                  sum(row['references_valid'] for row in scored), len(scored), flush=True)
            write_report(output/'report.json', report)
    retained = old_answers(model)
    report['historical_identical'] = all(old[q]['draft'] == row['draft'] for q, row in retained.items())
    report['seconds'] = round(time.monotonic() - started, 2)
    write_report(output/'report.json', report)
    print('LANGUAGE DIVERSITY COMPLETE', report['historical_identical'], report['seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--scenes', type=int, default=384)
    parser.add_argument('--epochs', type=int, default=3)
    args = parser.parse_args()
    if min(args.scenes, args.epochs) < 1:
        parser.error('Positive scenarios and epochs are required')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.output, device=args.device, scenes=args.scenes, epochs=args.epochs)

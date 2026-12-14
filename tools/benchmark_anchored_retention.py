"""Measure whether an active procedural writer can learn citations and retain prior replies."""
import argparse
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import cache, pack
from tools.train_evidence_footing import data
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import write_report


CITATION = ' A referência documental consta em [R].'
TASKS = ((1, 7), (0, 3))


def cited(start, scenes, groups, *, split):
    rows = []
    for row in data(start, scenes, split):
        if row.group not in groups:
            continue
        if split == 'test':
            tail = 'Inclua de onde saiu a informação com o marcador [R].\nResposta:'
        else:
            tail = 'Feche citando o registro técnico [R].\nResposta:'
        prompt = row.prompt.removesuffix('Resposta:') + tail
        values = {**row.values, 'R': f"especificação fictícia de {row.family}, seção 6.{len(rows) + 1}"}
        rows.append(replace(row, prompt=prompt, target=WORDING[row.group][0] + CITATION, values=values))
    return rows


@torch.inference_mode()
def evaluate(model, branch, rows):
    by_group = defaultdict(list)
    for row in rows:
        by_group[row.group].append(row)
    result = []
    for group, batch in by_group.items():
        with branch.activate(group):
            drafts = model.generate_many([row.prompt for row in batch], 165, valid_utf8=True)
        for row, draft in zip(batch, drafts):
            suffix = CITATION if 'R' in row.values else ''
            valid_wording = {(sentence + suffix).casefold() for sentence in WORDING[group]}
            bound = render_reply(draft, row.values)
            valid = bound is not None and draft.strip().casefold() in valid_wording
            result.append({'item': row.values['I'], 'family': row.family, 'group': group,
                           'technical_valid': valid, 'references_valid': bound is not None,
                           'answer': bound if valid else None, 'draft': draft})
    return result


def per_case_loss(branch, model, row_with_features):
    row, features = row_with_features
    hidden, labels = pack([features], 'cpu')
    return F.cross_entropy(model.output(branch.features(hidden, row.group)), labels)


def adapt(branch, model, optimizer, new, companion):
    optimizer.zero_grad(set_to_none=True)
    loss = (per_case_loss(branch, model, new) + per_case_loss(branch, model, companion)) / 2
    if not torch.isfinite(loss):
        raise ValueError('Non-finite citation adaptation objective')
    loss.backward()
    torch.nn.utils.clip_grad_norm_(branch.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()


def run(parent, adapter, archive, output, *, checkpoint_name, scenes, isolated=False):
    original = json.loads((archive/'report.json').read_text(encoding='utf-8'))
    pair = file_hash(parent), file_hash(adapter)
    if pair != (original['base_sha256'], original['adapter_sha256']):
        raise ValueError('Incompatible evidence archive')
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).eval()
    stable_rows = data(5180000, scenes, 'validation')
    replay_rows = data(5170000, scenes, 'train')
    memory = list(zip(replay_rows, cache(model, replay_rows, 'cpu')))
    support_rows = [cited(5200000 + i*10000, 4, task, split='validation') for i, task in enumerate(TASKS)]
    support = [list(zip(rows, cache(model, rows, 'cpu'))) for rows in support_rows]
    heldout = [cited(5250000 + i*10000, scenes, task, split='test') for i, task in enumerate(TASKS)]
    path = archive/f'{checkpoint_name}.pt'
    checkpoint = torch.load(path, map_location='cpu', weights_only=True)
    branch = ConditionedProcedure(model.norm, model.cfg.width, checkpoint['rank'], checkpoint['routes'])
    branch.load_state_dict(checkpoint['state'], strict=True)
    model.norm = branch
    params = [param for param in branch.parameters() if param.requires_grad]
    established = state(params)

    def measure(phase, citation_writer=branch):
        model.norm = branch
        old = evaluate(model, branch, stable_rows)
        model.norm = citation_writer
        try:
            return {'phase': phase, 'established': old,
                    'citation_a': evaluate(model, citation_writer, heldout[0]),
                    'citation_b': evaluate(model, citation_writer, heldout[1])}
        finally:
            model.norm = branch

    baseline = measure(0)
    report = {'base_sha256': pair[0], 'adapter_sha256': pair[1], 'writer_sha256': file_hash(path),
              'scope': 'Active writer. New citation field [R] and previously learned notes, fictional sources only.',
              'updates_per_stage': [len(items) for items in support], 'start': baseline, 'arms': {},
              'isolated_citation_path': isolated}
    write_report(output/'report.json', report)
    for mode in ('isolated',) if isolated else ('new_only', 'replay'):
        restore(params, established)
        writer = branch
        if isolated:
            torch.manual_seed(67312)
            actions = tuple(range(len(checkpoint['routes'])))
            writer = ProcedureGrowth(branch, model.cfg.width, 32, actions)
        active_parameters = [p for p in writer.parameters() if p.requires_grad]
        practice = list(memory)
        results = []
        for phase, shots in enumerate(support, 1):
            opt = torch.optim.AdamW(active_parameters, lr=0.0008)
            for i, new in enumerate(shots):
                companion = practice[(i*3) % len(practice)] if mode == 'replay' else new
                adapt(writer, model, opt, new, companion)
            practice.extend(shots)
            scores = measure(phase, writer)
            results.append(scores)
            report['arms'][mode] = results
            summary = [(sum(row['technical_valid'] for row in scores[key]), len(scores[key]))
                       for key in ('established', 'citation_a', 'citation_b')]
            print('CITATION RETENTION', mode, phase, summary, flush=True)
            write_report(output/'report.json', report)
        if isolated:
            old_drafts = [row['draft'] for row in baseline['established']]
            report['established_drafts_identical'] = all(
                [row['draft'] for row in phase['established']] == old_drafts for phase in results)
            report['added_parameters'] = sum(p.numel() for p in active_parameters)
            torch.save({'state': writer.state_dict(), 'rank': 32, 'actions': actions,
                        'base_sha256': pair[0], 'writer_sha256': report['writer_sha256']},
                       output/'citation-path.pt')
            print('CITATION ISOLATED COMPLETE', report['established_drafts_identical'], flush=True)
            write_report(output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'archive', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--checkpoint', choices=('sequential_uniform', 'sequential_weighted',
                                                'reptile_uniform', 'reptile_weighted'),
                        default='sequential_uniform')
    parser.add_argument('--scenes', type=int, default=2)
    parser.add_argument('--isolated', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.scenes <= 4:
        parser.error('Use one to four held-out scenes')
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.archive, args.output,
        checkpoint_name=args.checkpoint, scenes=args.scenes, isolated=args.isolated)

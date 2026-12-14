"""Test archived Kuma writers on fresh references without per-task weight updates."""
import argparse
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from tools.benchmark_growth_meta import merge_adapters
from tools.train_evidence_footing import data, evaluate_results
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


RAW_FIELDS = {
    0: 'Total confirmado na fonte e lançado na PPU: [Q]. Comprovação de medição prevista: [C].',
    1: 'Quantidade na ET: campo vazio. Quantidade registrada na PPU: [P].',
    3: 'Lançamento no quadro técnico: item [I] em duas linhas, quantidade [Q] em cada uma.',
    7: 'Quantidade publicada na ET: [E]. Quantidade registrada na PPU: [P].',
}


def field_layout(row):
    subject = row.source['et_items'][0]['service']
    index = '' if row.group == 3 else 'Item [I]. '
    prompt = (f'Revisão de {subject}.\n{index}{RAW_FIELDS[row.group]}\n'
              'Escreva o encaminhamento em português.\nResposta:')
    return replace(row, prompt=prompt)


@torch.inference_mode()
def evaluate(model, branch, rows, batch_size):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.group].append(row)
    outcomes = []
    for group, group_rows in grouped.items():
        with branch.activate(group):
            for start in range(0, len(group_rows), batch_size):
                batch = group_rows[start:start+batch_size]
                drafts = model.generate_many([row.prompt for row in batch], 145, valid_utf8=True)
                for row, draft in zip(batch, drafts):
                    bound = render_reply(draft, row.values)
                    approved = bound is not None and draft.strip().casefold() in {
                        sentence.casefold() for sentence in WORDING[group]
                    }
                    outcomes.append({'group': group, 'family': row.family, 'item': row.values['I'],
                                     'exact_references': bound is not None, 'technical_valid': approved,
                                     'draft': draft, 'answer': bound if approved else None})
    return outcomes


def run(parent, adapter, archive, output, *, scenes, batch_size):
    previous = json.loads((archive/'report.json').read_text())
    base_hash, adapter_hash = file_hash(parent), file_hash(adapter)
    if (previous['base_sha256'], previous['adapter_sha256']) != (base_hash, adapter_hash):
        raise ValueError('Evidence experiment and local weights do not match')
    def order(name):
        return evaluate_results(previous['arms'][name]['validation'])

    selected = [max((f'{mode}_uniform', f'{mode}_weighted'), key=order)
                for mode in ('sequential', 'reptile')]
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).eval()
    norm = model.norm
    rows = data(4021000, scenes, 'test')
    payload = {'base_sha256': base_hash, 'adapter_sha256': adapter_hash, 'selected_on_prior_validation': selected,
               'scope': 'Held-out fictional evidence copy, zero-shot, equivalent fields with two question layouts.',
               'cases_per_layout': len(rows), 'batch_size': batch_size, 'results': {}}
    for name in selected:
        path = archive/f'{name}.pt'
        trained = torch.load(path, map_location='cpu', weights_only=True)
        branch = ConditionedProcedure(norm, model.cfg.width, trained['rank'], trained['routes'])
        branch.load_state_dict(trained['state'], strict=True)
        model.norm = branch
        arm = {'checkpoint_sha256': file_hash(path)}
        for key, examples in (('explained_finding', rows), ('field_layout', [field_layout(row) for row in rows])):
            ratings = evaluate(model, branch, examples, batch_size)
            arm[key] = ratings
            payload['results'][name] = arm
            print('ZERO-SHOT', name, key, evaluate_results(ratings), len(ratings), flush=True)
            write_report(output/'report.json', payload)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'archive', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--scenes', type=int, default=8)
    parser.add_argument('--batch-size', type=int, default=4)
    args = parser.parse_args()
    if min(args.scenes, args.batch_size) < 1:
        parser.error('Positive scenarios and batch size required')
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.archive, args.output, scenes=args.scenes, batch_size=args.batch_size)

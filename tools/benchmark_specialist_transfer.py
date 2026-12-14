"""Test previously selected procedural architectures on new wording and item IDs."""
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import action_update, cache, rate, reply, samples, service
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import GROUPS, restore, state
from tools.train_procedure_staircase import write_report


SIGNALS = {
    0: 'O total coincide na ET e na PPU. O comprovante atende ao critério de medição',
    1: 'A linha traz um número, mas o escopo publicado não define quantas unidades há',
    3: 'O quadro técnico registra duas linhas para o mesmo código da especificação',
    7: 'A especificação indica um quantitativo diferente daquele anotado no quadro técnico',
}


def tasks():
    rows = defaultdict(lambda: defaultdict(dict))
    for row in samples(6010000, 32, 'test'):
        if row.group not in GROUPS:
            continue
        source = row.source
        prompt = (f'Faça a conferência da ET com a PPU de {service(row)}. '
                  f'Local {source["place"]}. Período {source["period"]}.\n'
                  f'Para o item [I], a conferência mostra o seguinte: {SIGNALS[row.group]}.\n'
                  'Qual encaminhamento você registra para esse item?\nResposta:')
        context = (source['place'], source['period'])
        rows[service(row)][context].setdefault(row.group, replace(row, prompt=prompt))
    if len(rows) != 4 or any(len(contexts) < 4 for contexts in rows.values()):
        raise ValueError('Need four distinct full scenarios per reserved family')
    result = []
    for family, contexts in sorted(rows.items()):
        cases = [episode[group] for episode in list(contexts.values())[:4] for group in GROUPS]
        result.append((family, cases[:8], cases[8:16]))
    return result


def run(parent, adapter, previous, output, device='cuda'):
    existing = json.loads((previous/'report.json').read_text())
    pair = file_hash(parent), file_hash(adapter)
    if pair != (existing['base_sha256'], existing['adapter_sha256']):
        raise ValueError('Incompatible specialist archive')
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    held_out = [(family, support, cache(model, support, device), query) for family, support, query in tasks()]
    norm = model.norm
    report = {'base_sha256': pair[0], 'adapter_sha256': pair[1],
              'scope': 'Fictional held-out services, fresh wording and IDs, verified action supplied to the route.',
              'arms': {}}
    names = tuple(dict.fromkeys((*existing['validation_leaders'], 'split_sequential')))
    for name in names:
        path = previous/f'{name}.pt'
        weights = torch.load(path, map_location=device, weights_only=True)
        branch = ConditionedProcedure(norm, model.cfg.width, weights['rank'], weights['routes']).to(device)
        branch.load_state_dict(weights['state'], strict=True)
        model.norm = branch
        params = [p for p in branch.parameters() if p.requires_grad]
        initial = state(params)
        report['arms'][name] = {'checkpoint_sha256': file_hash(path), 'families': []}
        for family, support, features, query in held_out:
            restore(params, initial)
            before = [reply(model, branch, row, row.group) for row in query]
            optimizer = torch.optim.AdamW(params, lr=0.0008)
            for row, hidden in zip(support, features):
                action_update(branch, model, optimizer, (row.group, [hidden]), device)
            after = [reply(model, branch, row, row.group) for row in query]
            report['arms'][name]['families'].append({'family': family, 'before': before, 'after': after})
            print('SPECIALIST TRANSFER', name, family, rate(before), rate(after), len(after), flush=True)
            write_report(output/'report.json', report)
    print('SPECIALIST TRANSFER COMPLETE', flush=True)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    args = parser.parse_args()
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.previous, args.output, args.device)

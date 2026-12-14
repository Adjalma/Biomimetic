"""Fit an isolated ET location projection on fictional headers."""
import argparse
from pathlib import Path
import random

import torch
from torch.nn.functional import cross_entropy

from kuma_native.continuation import load_parent
from kuma_native.evidence_learning import features
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.joint_evidence import JointSpanHead, collate, line_with_spans
from kuma_native.long_training import file_hash


def train(parent, checkpoint, output, *, varied=False):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Unexpected base checkpoint')
    state = torch.load(checkpoint, map_location='cpu', weights_only=True)
    if state.get('format') != 'kuma-joint-span-v1' or state.get('parent_sha256') != ACTIVE_198M_SHA:
        raise ValueError('Unexpected joint checkpoint')
    backbone = load_parent(parent).eval().requires_grad_(False)
    head = JointSpanHead(backbone.cfg.width, adapt_location=True).requires_grad_(False)
    missing, unexpected = head.load_state_dict(state['weights'], strict=False)
    if set(missing) != {'location.weight', 'location.bias'} or unexpected:
        raise ValueError('Expected the original GRU checkpoint')
    with torch.no_grad():
        head.location.weight.copy_(head.output.weight[2:4])
        head.location.bias.copy_(head.output.bias[2:4])
    head.location.requires_grad_(True)
    rng = random.Random(842)
    rows = []
    for index in range(128 if varied else 64):
        labels = ['Objeto', rng.choice(['Local', 'Local de execução', 'Unidade de execução']),
                  'Prazo', 'Limite']
        values = [
            rng.choice(['Revisão de iluminação', 'Instalação de divisórias', 'Inventário de equipamentos']),
            rng.choice(['Unidade', 'Pavilhão', 'Galpão', 'Bloco']) + ' '
            + rng.choice(['Ipê', 'Cedro', 'Oeste', 'do Lago']) + (f' {index}' if index % 2 else ''),
            f'{rng.randint(8, 99)} dias',
            rng.choice(['Somente área coberta', 'Sem obras civis']),
        ]
        if varied:
            if index % 4 == 0:
                values[1] += f', avenida do Bosque, {rng.randint(10, 999)}, sala {index + 1}'
            elif index % 4 == 1:
                values[1] += f'\nPiso {index % 7 + 1}, acesso pela portaria leste'
            elif index % 4 == 2:
                values[1] = f'Av. das Palmeiras, {index + 10}, depósito provisório'
            else:
                values[1] = rng.choice(['Unidade Beija-Flor', 'Edifício das Nuvens', 'Centro Arco Azul'])
            if index % 3:
                labels.append(rng.choice(['Endereço administrativo', 'Local de referência']))
                values.append(f'Anexo de apoio {rng.randint(12, 70)}')
        order = rng.sample(range(len(labels)), len(labels))
        source, target = line_with_spans(labels, values, order, rng.choice([' ; ', '\n; ']))
        rows.append((features(backbone, source), 1, target))
    optimizer = torch.optim.AdamW(head.location.parameters(), lr=0.003)
    for _ in range(20):
        rng.shuffle(rows)
        for start in range(0, len(rows), 16):
            x, kinds, lengths, labels = collate(rows[start:start + 16], 'cpu')
            logits = head(x, kinds, lengths)[:, 2:4]
            loss = cross_entropy(logits.flatten(0, 1), labels[:, 2:4].flatten())
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
    with output.open('xb') as stream:
        torch.save({**state, 'weights': head.state_dict(),
                    'location_source_sha256': file_hash(checkpoint)}, stream)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'checkpoint', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--varied', action='store_true')
    args = parser.parse_args()
    torch.set_num_threads(4)
    train(args.parent, args.checkpoint, args.output, varied=args.varied)

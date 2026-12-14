"""Compare ET location heads on fictional, pre-segmented headers."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.continuation import load_parent
from kuma_native.evidence_learning import features
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.joint_evidence import JointSpanHead, line_with_spans
from kuma_native.joint_review import location_review
from kuma_native.joint_location import select_location
from kuma_native.long_training import file_hash


@torch.inference_mode()
def evaluate(parent, checkpoints):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma base')
    model = load_parent(parent).eval()
    heads = {}
    for path in checkpoints:
        state = torch.load(path, weights_only=True, map_location='cpu')
        if state.get('parent_sha256') != ACTIVE_198M_SHA or state.get('format') != 'kuma-joint-span-v1':
            raise ValueError(f'Incompatible checkpoint: {path.name}')
        weights = state['weights']
        head = JointSpanHead(model.cfg.width, adapt_location='location.weight' in weights).eval()
        head.load_state_dict(weights)
        heads[path.name] = head
    records = []
    sites = (
        'Polo Cultural do Estuário, portão 3, sala 115',
        'Travessa da Lua, 240\nTorre leste, segundo pavimento',
        'Centro Comunitário do Horizonte',
        'Praça do Farol, 27, setor de triagem',
        'Laboratório Pôr do Sol\nEntrada pelo corredor verde',
        'Posto Fluvial do Mirante, módulo D',
        'Mercado do Norte, ala de exposições',
        'Centro Cívico dos Girassóis, edifício 6',
    )
    for i, site in enumerate(sites):
        for variant in ('explicit', 'missing', 'conflict'):
            labels = ['Objeto', 'Local', 'Prazo', 'Local de referência']
            values = ['Catalogação de cartas náuticas', site, '28 dias', 'Sede administrativa']
            order = list(range(i % 4, 4)) + list(range(i % 4))
            if variant == 'missing':
                order.remove(1)
            if variant == 'conflict':
                labels.append('Local de execução')
                values.append('Depósito Caju')
                order.append(4)
            source, _ = line_with_spans(labels, values, order, '\n; ' if i % 2 else ' ; ')
            emb = features(model, source).unsqueeze(0)
            raw = source.encode()
            results = {}
            for name, head in heads.items():
                logits = head(emb, torch.tensor([1]), torch.tensor([len(raw)]))
                a, b = logits[0, 2:4].argmax(-1).tolist()
                guess = raw[a:b + 1].decode(errors='replace').strip()
                selected, review = select_location(source, *logits[0, 2:4])
                results[name] = {
                    'prediction': guess, 'review': location_review(source, guess),
                    'candidate': selected.text if selected else None,
                    'candidate_review': review,
                    'source_bytes': [selected.start, selected.end] if selected else None,
                }
            records.append({'variant': variant, 'expected': site if variant == 'explicit' else None, 'results': results})
    return records


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent', type=Path)
    parser.add_argument('checkpoints', type=Path, nargs='+')
    args = parser.parse_args()
    torch.set_num_threads(4)
    print(json.dumps(evaluate(args.parent, args.checkpoints), ensure_ascii=False, indent=2))

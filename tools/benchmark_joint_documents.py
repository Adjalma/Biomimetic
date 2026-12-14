"""Evaluate the joint GRU on fictional contracts, with strict document scoring."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.continuation import load_parent
from kuma_native.evidence_learning import features
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.joint_evidence import JointSpanHead, line_with_spans
from kuma_native.long_training import file_hash
from kuma_native.joint_review import ppu_review
from kuma_native.joint_location import select_location
from tools.make_independent_et_ppu import FAMILIES


def cases():
    for family, (subject, services) in sorted(FAMILIES.items()):
        for variant in ('canonical', 'wrapped', 'missing', 'conflict'):
            header = ['Objeto', 'Local', 'Prazo', 'Limite']
            fields = ['Item', 'Serviço', 'Unidade', 'Quantidade', 'Aceite']
            rows = [(1, header, [subject, 'Unidade Aurora', '37 dias', 'Sem materiais'])]
            for identifier, (service, unit, acceptance) in enumerate(services, 1):
                values = [str(identifier), service, unit, '31', acceptance]
                rows.append((0, fields, values))
            parts = []
            for kind, labels, values in rows:
                order = list(range(len(labels)))
                if variant == 'missing' and kind == 0:
                    order.remove(3)
                if variant == 'wrapped':
                    order.reverse()
                source, gold = line_with_spans(labels, values, order)
                if variant == 'wrapped':
                    source = source.replace(' ; ', '\n; ')
                parts.append((kind, source, [values[i] for i in range(len(labels))], gold))
            if variant == 'conflict':
                kind, labels, values = rows[-1]
                competing = [*values]
                competing[3] = '71'
                source, gold = line_with_spans(labels, competing, range(len(labels)))
                parts.append((kind, source, competing, gold))
            yield family, variant, parts


@torch.inference_mode()
def evaluate(parent, checkpoint):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected the verified Kuma 198M checkpoint')
    state = torch.load(checkpoint, map_location='cpu', weights_only=True)
    if state.get('format') != 'kuma-joint-span-v1' or state.get('parent_sha256') != ACTIVE_198M_SHA:
        raise ValueError('GRU checkpoint is incompatible')
    backbone = load_parent(parent).eval()
    head = JointSpanHead(backbone.cfg.width, adapt_location='location.weight' in state['weights']).eval()
    head.load_state_dict(state['weights'], strict=True)
    records = []
    for family, variant, parts in cases():
        predicted = []
        ppu_inputs = []
        location_candidate = None
        location_needs_review = None
        for kind, source, expected, gold in parts:
            raw = source.encode()
            embedding = features(backbone, source)
            logits = head(embedding.unsqueeze(0), torch.tensor([kind]), torch.tensor([len(raw)]))
            offsets = logits[0].argmax(-1).tolist()
            values = [
                raw[start:end + 1].decode(errors='replace').strip()
                for start, end in zip(offsets[::2], offsets[1::2])
            ][:len(expected)]
            predicted.append((kind, values, expected, gold))
            if kind == 0:
                ppu_inputs.append((source, values))
            else:
                location_candidate, location_needs_review = select_location(source, *logits[0, 2:4])
        # Evaluate the GRU alone. It has no missing-field or conflict decision.
        ppu = [row for row in predicted if row[0] == 0]
        header = next(row for row in predicted if row[0] == 1)
        review = ppu_review(ppu_inputs)
        et_matches = {name: header[1][i] == header[2][i]
                      for i, name in enumerate(('object', 'location', 'deadline', 'limits'))}
        et_matches['services'] = all(v[1] == e[1] for _, v, e, _ in ppu)
        et_matches['acceptance'] = all(v[4] == e[4] for _, v, e, _ in ppu)
        location_verified = location_candidate is not None and location_needs_review is None
        complete = variant in ('canonical', 'wrapped')
        corrected_header = header[1].copy()
        if location_verified:
            corrected_header[1] = location_candidate.text
        records.append({
            'candidate_location_exact': location_verified and corrected_header[1] == header[2][1],
            'candidate_location_review': location_needs_review,
            'et_evidence_exact_with_candidate': complete and location_verified
            and corrected_header == header[2] and all(v[1:] == e[1:] for _, v, e, _ in ppu),
            'ppu_review_reason': review, 'et_component_matches': et_matches,
            'family': family, 'variant': variant,
            'ppu_exact': variant in ('canonical', 'wrapped') and all(v[:4] == e[:4] for _, v, e, _ in ppu),
            'et_evidence_exact': variant in ('canonical', 'wrapped') and header[1] == header[2]
            and all(v[1:] == e[1:] for _, v, e, _ in ppu),
            'expected_review': variant in ('missing', 'conflict'),
            'missing_quantity_predictions': [v[3] for _, v, _, _ in ppu] if variant == 'missing' else [],
        })
    return {'head_sha256': file_hash(checkpoint), 'synthetic': True,
            'scope': 'document-level aggregation over pre-segmented evidence; no prose generation',
            'records': records}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent', type=Path)
    parser.add_argument('checkpoint', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    print(json.dumps(evaluate(args.parent, args.checkpoint), ensure_ascii=False, indent=2))

"""Evaluate whole fictional contracts with automatically extracted evidence."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

import torch

from kuma_native.continuation import load_parent
from kuma_native.document_evidence import DocumentReview, extract_document
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.joint_evidence import JointSpanHead
from kuma_native.joint_location import rank_document_location
from kuma_native.long_training import file_hash


FAMILIES = (
    ('Conservação de globos', 'Pavilhão Curió\n  Anexo 2, portaria leste'),
    ('Digitalização de partituras', 'Travessa do Sol, 24, sala 11'),
    ('Montagem de aquários didáticos', 'Centro Coral, ala norte'),
    ('Inspeção de painéis cenográficos', 'Oficina Jacarandá\n  Piso térreo, acesso lateral'),
)


def cases():
    for index, (subject, site) in enumerate(FAMILIES):
        header = f'# Contrato fictício {index + 1}\n\nObjeto: {subject}\n'
        header += 'Local de referência: Sede provisória\n'
        header += f'Local de execução: {site}\nPrazo: 27 dias\nLimite: Sem aquisição\n\n'
        item1 = 'Item 17: Serviço: Limpeza de conjunto; Unidade: lote; Quantidade: 34\n'
        item2 = 'Item 3:\nServiço: Registro de conjunto\nUnidade: conjunto\nQuantidade: 9,5\n'
        criteria = 'Aceite do item 3: laudo assinado\nAceite do item 17: ficha de vistoria\n'
        source = header + item1 + item2 + '\n' + criteria
        correct = {
            3: ('Registro de conjunto', 'conjunto', '9,5', 'laudo assinado'),
            17: ('Limpeza de conjunto', 'lote', '34', 'ficha de vistoria'),
        }
        gold = ((subject, site, '27 dias', 'Sem aquisição'), correct)
        yield index, 'valid', source, gold
        yield index, 'acceptance_before_items', header + criteria + item2 + item1, gold
        yield index, 'missing_quantity', source.replace('Quantidade: 9,5\n', ''), 'missing:quantity'
        yield index, 'conflicting_location', source.replace('Prazo:', 'Local: Outro anexo\nPrazo:'), 'conflict:location'
        yield index, 'orphan_acceptance', source.replace('Aceite do item 17:', 'Aceite do item 29:'), 'orphan_acceptance'
        yield index, 'unlabelled_item', source.replace('Item 17:', 'Grupo 17:'), 'orphan_item_field'


@torch.inference_mode()
def evaluate(parent, checkpoint):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma base')
    state = torch.load(checkpoint, weights_only=True, map_location='cpu')
    if state.get('parent_sha256') != ACTIVE_198M_SHA or state.get('format') != 'kuma-joint-span-v1':
        raise ValueError('Incompatible joint GRU checkpoint')
    backbone = load_parent(parent).eval()
    weights = state['weights']
    head = JointSpanHead(backbone.cfg.width, adapt_location='location.weight' in weights).eval()
    head.load_state_dict(weights)
    records = []
    for family, variant, source, gold in cases():
        record = {'family': family, 'variant': variant, 'source': source}
        try:
            header, items, references = extract_document(source)
        except DocumentReview as error:
            record.update(review=str(error), correct_review=str(error) == gold)
        else:
            values = tuple(header[k].text for k in ('object', 'location', 'deadline', 'limits'))
            rows = {item: tuple(row[k].text for k in ('service', 'unit', 'quantity', 'acceptance'))
                    for item, row in items.items()}
            candidate, review = rank_document_location(backbone, head, header, references)
            evidence = [*header.values(), *references, *(span for row in items.values() for span in row.values())]
            record.update(
                review=review, et_exact=(values, rows) == gold and review is None,
                ppu_exact=not isinstance(gold, str)
                and {item: row[:3] for item, row in rows.items()} == {item: row[:3] for item, row in gold[1].items()},
                location_ranked=candidate.text if candidate else None,
                source_offsets_verified=all(source.encode()[e.start:e.end].decode() == e.text for e in evidence),
                header={key: asdict(span) for key, span in header.items()},
                items={item: {key: asdict(span) for key, span in row.items()} for item, row in items.items()},
            )
        records.append(record)
    return {'base_sha256': ACTIVE_198M_SHA, 'head_sha256': file_hash(checkpoint),
            'scope': 'fictional plain text with explicit labels and item identifiers',
            'records': records}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent', type=Path)
    parser.add_argument('checkpoint', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    print(json.dumps(evaluate(args.parent, args.checkpoint), ensure_ascii=False, indent=2))

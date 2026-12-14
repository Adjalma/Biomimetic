"""Challenge three technical clauses using public quantities and clearly labeled overlays."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report
from tools.train_technical_draft import Clause, WORDING, evaluate, scores


QUESTIONS = (
    'Enunciado de objeto [S]. Local designado [L]. Janela de execução [D].\nRedija o trecho do escopo.',
    'O dado de referência publicado para a linha foi [Q].\nRedija a entrada correspondente do quadro técnico.',
    'O quantitativo de referência está pendente.\nRegistre o encaminhamento para a linha técnica.',
    'O documento previsto para comprovar o aceite é [A].\nRedija a comprovação para a ficha de medição.',
    'O meio de comprovação ainda aguarda definição.\nRegistre o encaminhamento para a ficha de medição.',
)


def load_public(directory):
    from tools.benchmark_public_procedure_overlay import NAMES, checked_contract

    manifest = json.loads((directory/'manifest.json').read_bytes())
    result = []
    for notice in NAMES:
        verified = checked_contract(directory, notice, manifest[notice])
        records = json.loads((directory/f'{notice}-items.json').read_bytes())
        descriptions = {row['numeroItem']: row['descricao'] for row in records}
        ids = sorted(verified)
        for ident in sorted({ids[0], ids[len(ids)//2], ids[-1]}):
            row = verified[ident]
            description = ' '.join(descriptions[ident].split())[:88]
            if notice in ('ufsm-equipment', 'official-materials', 'school-food'):
                description = 'fornecimento de ' + description
            result.append({'notice': notice, 'identifier': str(ident), 'service': description,
                           'quantity': row['quantity'].text, 'unit': row['unit'].text,
                           'source': row['quantity'].source, 'source_record': row['quantity'].ref})
    return result


def build(public):
    rows, metadata = [], {}
    for record in public:
        for option in range(4):
            q_yes, a_yes = option in (0, 1), option in (0, 2)
            item = f"{record['notice']}/{record['identifier']}/{option}"
            title = 'Chegou para revisão o item [I]. O assunto é ' if option % 2 else 'Quadro em análise. Item [I] de '
            scope = {'S': record['service'], 'L': 'setor fictício Cedro', 'D': 'janela fictícia de vistoria'}
            quantity = f"{record['quantity']} {record['unit']}"
            groups = [(0, scope), (1, {'Q': quantity}) if q_yes else (2, {}),
                      (3, {'A': 'ficha fictícia de aceite assinada'}) if a_yes else (4, {})]
            for group, fields in groups:
                prompt = f"{title}{record['service']}.\n{QUESTIONS[group]}\nResposta:"
                rows.append(Clause(item, group, prompt, WORDING[group][0], {'I': record['identifier'], **fields}, {}))
            metadata[item] = {**record, 'quantity_available_in_overlay': q_yes, 'evidence_available_in_overlay': a_yes}
    return rows, metadata


def run(parent, adapter, previous, output, public, *, device='cuda'):
    output.mkdir(parents=True)
    references = (file_hash(parent), file_hash(adapter))
    archived = json.loads((previous/'report.json').read_text())
    if references != (archived['base_sha256'], archived['adapter_sha256']):
        raise ValueError('The archived clause writer and language weights do not match')
    cases, origins = build(public)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    norm = model.norm
    report = {'base_sha256': references[0], 'adapter_sha256': references[1],
              'public_items': len(public), 'drafts_per_arm': len(cases)//3, 'arms': {},
              'scope': 'Quantity and item description from PNCP. Location, period, evidence and missing-field overlays are fictional.'}
    for name in ('section_sequential', 'evidence_state_sequential', 'evidence_state_reptile'):
        path = previous/f'{name}.pt'
        saved = torch.load(path, map_location=device, weights_only=True)
        branch = ConditionedProcedure(norm, model.cfg.width, saved['rank'], saved['routes']).to(device)
        branch.load_state_dict(saved['state'], strict=True)
        model.norm = branch
        results = evaluate(model, branch, cases)
        report['arms'][name] = {'checkpoint_sha256': file_hash(path), 'scores': scores(results),
                               'results': [{**row, **origins[row['item']]} for row in results]}
        print('PUBLIC MINUTA', name, scores(results), len(results), flush=True)
        write_report(output/'report.json', report)
    print('PUBLIC MINUTA COMPLETE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'previous', 'output', 'public'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--device', choices=('cpu','cuda'), default='cuda')
    args = parser.parse_args()
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.previous, args.output, load_public(args.public), device=args.device)

"""Measure two ways of formatting the same ET/PPU facts before generating a draft."""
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


QUESTIONS = {
    0: 'Enunciado de objeto [S]. Local designado [L]. Janela de execução [D].\nRedija o trecho do escopo.',
    2: 'O quantitativo de referência está pendente.\nRegistre o encaminhamento para a linha técnica.',
    4: 'O meio de comprovação ainda aguarda definição.\nRegistre o encaminhamento para a ficha de medição.',
}
LAYOUTS = {
    'message': 'Chegou para revisão o item [I]. O assunto é {description}.',
    'structured': 'Quadro em análise. Item [I] de {description}.',
}


def load_public(directory):
    from tools.benchmark_public_procedure_overlay import checked_contract

    manifest = json.loads((directory/'manifest.json').read_bytes())
    result = []
    for notice in ('official-materials', 'ufsm-equipment'):
        verified = checked_contract(directory, notice, manifest[notice])
        descriptions = {row['numeroItem']: row['descricao'] for row in
                        json.loads((directory/f'{notice}-items.json').read_bytes())}
        ids = sorted(verified)
        excluded = {ids[0], ids[len(ids)//2], ids[-1]}
        pool = [index for index in ids if index not in excluded]
        for number in (pool[i*len(pool)//12] for i in range(12)):
            item = verified[number]
            summary = ' '.join(descriptions[number].split())[:88]
            result.append({'notice': notice, 'identifier': str(number), 'service': 'fornecimento de ' + summary,
                           'source': item['quantity'].source, 'source_record': item['quantity'].ref})
    return result


def clauses(items, heading):
    result = []
    for item in items:
        ref = f"{item['notice']}/{item['identifier']}"
        for group in (0, 2, 4):
            values = {'I': item['identifier']}
            if group == 0:
                values.update(S=item['service'], L='setor fictício Nascente', D='etapa fictícia de entrega')
            prompt = f"{heading.format(description=item['service'])}\n{QUESTIONS[group]}\nResposta:"
            result.append(Clause(ref, group, prompt, WORDING[group][0], values, item))
    return result


def run(parent, adapter, archive, output, public, *, device='cuda'):
    output.mkdir(parents=True)
    reference = file_hash(parent), file_hash(adapter)
    previous = json.loads((archive/'report.json').read_text())
    if reference != (previous['base_sha256'], previous['adapter_sha256']):
        raise ValueError('Mismatched technical drafting weights')
    name = 'evidence_state_reptile'
    checkpoint = archive/f'{name}.pt'
    saved = torch.load(checkpoint, weights_only=True, map_location=device)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    branch = ConditionedProcedure(model.norm, model.cfg.width, saved['rank'], saved['routes']).to(device)
    branch.load_state_dict(saved['state'], strict=True)
    model.norm = branch
    report = {'base_sha256': reference[0], 'adapter_sha256': reference[1], 'writer_sha256': file_hash(checkpoint),
              'scope': 'New public IDs and descriptions with fictional missing quantity and evidence. Frozen weights.',
              'cases_per_layout': len(public), 'sources': public, 'arms': {}}
    for label, heading in LAYOUTS.items():
        rows = evaluate(model, branch, clauses(public, heading))
        passed = sum(part['technical_valid'] for row in rows for part in row['parts'] if part['group'] == 2)
        report['arms'][label] = {'complete_and_clauses': scores(rows), 'quantity_pending_correct': passed, 'rows': rows}
        print('DRAFT LAYOUT', label, scores(rows), 'quantity_pending', passed, len(rows), flush=True)
        write_report(output/'report.json', report)
    print('DRAFT LAYOUT COMPLETE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'archive', 'output', 'public'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--device', choices=('cpu','cuda'), default='cuda')
    args = parser.parse_args()
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.archive, args.output, load_public(args.public), device=args.device)

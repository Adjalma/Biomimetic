"""Compare Reptile and sequential adaptation on matched fictional ET and PPU findings."""
import argparse
from copy import deepcopy
from pathlib import Path
import random

import torch
from torch import nn

from kuma_native.continuation import load_parent
from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from tools.benchmark_contract_adaptation import gate, hits, update
from tools.train_natural_contract_qa import ACTIVE_198M_SHA
from tools.train_procedure_staircase import VARIANTS, exercise, write_report


OLD = (
    'Conferência de guarda de acervo',
    'Vistoria de áreas de exposição',
    'Composição de catálogo',
    'Organização de almoxarifado',
)
NEW = (
    'Recebimento de equipamentos de audiovisual',
    'Documentação de mostruários itinerantes',
    'Inventário de instrumentos de sopro',
)


def observation(case, domain, layout):
    source = case.source
    fact = source['et_items'][0]
    measure = source['measurement'][0]
    fact_lines = (
        f"ET item {fact['item']} | unidade {fact['unit']} | quantidade {fact['quantity'] or 'em branco'}",
        f"ET aceita: {fact['acceptance']}",
    )
    ppu_lines = [
        f"PPU item {row['item']} | unidade {row['unit']} | quantidade {row['quantity']}"
        + (f" | preço {row['unit_price']}" if 'unit_price' in row else '')
        for row in source['ppu']
    ]
    measurement = f"Medição | unidade {measure['unit']} | prova apresentada: {measure['evidence']}"
    sections = (*fact_lines, *ppu_lines, measurement, source['technical_text'])
    ordered = sections if layout % 2 == 0 else (measurement, *ppu_lines, *fact_lines, source['technical_text'])
    return domain + '\n' + '\n'.join(text for text in ordered if text)


def encode(base, domains, split):
    result = {}
    for position, domain in enumerate(domains):
        rows = []
        for layout in range(4):
            for label in range(len(VARIANTS)):
                index = (position * 4 + layout) * len(VARIANTS) + label
                case = exercise(index, split)
                text = observation(case, domain, layout)
                rows.append((question_vector(base, text), label, text))
        result[domain] = rows
    return result


def doses(rows):
    count = len(VARIANTS)
    return rows[:count], rows[count:2*count], rows[2*count:]


def fit_models(encoded, seed):
    torch.manual_seed(seed)
    sampler = random.Random(seed)
    width = encoded[OLD[0]][0][0].numel()
    reptile = nn.Linear(width, len(VARIANTS))
    sequential = deepcopy(reptile)
    for _ in range(32):
        adaptations = []
        for family in sampler.sample(OLD, 2):
            first, second, _ = doses(encoded[family])
            available = first + second
            fast = deepcopy(reptile)
            for _ in range(3):
                batch = sampler.sample(available, 10)
                update(fast, batch, lr=0.6)
                update(sequential, batch, lr=0.6)
            adaptations.append(fast)
        with torch.no_grad():
            for center, updates in zip(reptile.parameters(), zip(*(m.parameters() for m in adaptations))):
                center.lerp_(torch.stack(updates).mean(0), 0.6)
    return {'reptile': reptile, 'sequential': sequential}


def run(parent, output):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma 198M')
    base = load_parent(parent).eval()
    old = encode(base, OLD, 'train')
    new = encode(base, NEW, 'test')
    replay = [row for entries in old.values() for row in doses(entries)[1]]
    old_query = {family: doses(rows)[2] for family, rows in old.items()}
    records = []
    for seed in (17, 23, 41, 67, 101):
        for method, model in fit_models(old, seed).items():
            old_before = {family: hits(model, rows) for family, rows in old_query.items()}
            for family, rows in new.items():
                first, _, query = doses(rows)
                before = hits(model, query)
                candidate = deepcopy(model)
                steps = []
                for epoch in range(1, 4):
                    update(candidate, first, lr=0.6)
                    update(candidate, replay[epoch-1::3], lr=0.3)
                    score = hits(candidate, query)
                    retained = {name: hits(candidate, old_rows) for name, old_rows in old_query.items()}
                    steps.append({'adaptation_updates': 2 * epoch, 'new_correct': score,
                                  'old_by_family': retained,
                                  'passed': gate(old_before, retained, before, score)})
                records.append({'seed': seed, 'method': method, 'family': family,
                                'new_before': before, 'new_total': len(query),
                                'support_count': len(first), 'old_before': old_before, 'steps': steps})
    report = {'base_sha256': ACTIVE_198M_SHA,
              'scope': 'Fictional ET/PPU finding classification with a frozen Kuma encoder and a trained head.',
              'pre_adaptation_training_updates_each': 192,
              'old_test_cases': sum(len(rows) for rows in old_query.values()),
              'records': records}
    write_report(output, report)
    for method in ('reptile', 'sequential'):
        tests = [row for row in records if row['method'] == method]
        print(method, 'before', sum(r['new_before'] for r in tests),
              'after', [sum(r['steps'][i]['new_correct'] for r in tests) for i in range(3)],
              'total', sum(r['new_total'] for r in tests),
              'retention_gate', [sum(r['steps'][i]['passed'] for r in tests) for i in range(3)], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    run(args.parent, args.output)

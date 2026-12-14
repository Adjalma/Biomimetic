"""Measure sensitivity of the active quantity writer on matched fictional cases."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from kuma_native.verified_quantities import quantity_label
from tools.benchmark_quantity_branching import ACTION, measure
from tools.train_procedure_staircase import write_report
from tools.train_quantity_language_diversity import Case
from tools.validate_kuma_unified import read


FIXTURES = (
    ('montagem de placas de leitura', 'lote', '3', '5'),
    ('limpeza de suportes de barro', 'unidade', '21', '12'),
    ('organização de cadernos de reserva', 'caixa', '1', '2'),
    ('restauro de painéis de tecido', 'm²', '2.5', '3'),
    ('inventário de lupas portáteis', 'peça', '1234', '1243'),
    ('tratamento de molduras em madeira', 'hora', '0.5', '0.75'),
    ('acondicionamento de cartões de cor', 'kit', '0', '1'),
    ('catalogação de películas de demonstração', 'rolo', '34', '43'),
    ('conferência de selos de catálogo', 'conjunto', '9', '19'),
    ('triagem de pranchas didáticas', 'lote', '2', '1'),
    ('revisão de luminárias do acervo', 'unidade', '101', '110'),
    ('limpeza de bases de exposição', 'm²', '12.50', '12.05'),
)
DATA = 'Parecer de {family}. Para o item [I], a ET confirma [E] e a PPU registra [P].'
QUERIES = {
    'direct': 'Informe o ajuste de quantitativo da PPU.',
    'question': 'Qual quantidade fica na PPU depois de conferir a ET?',
    'informal': 'Que número a gente precisa acertar na planilha?',
}


def run(profile, source, output):
    active, prior = read(profile), read(source)
    if not prior['retention_gate'] or prior['sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the verified retention for the active checkpoint')
    rows = [Case(ACTION, DATA.format(family=family), '',
                 {'I': f'{index}.41', 'E': quantity_label(Decimal(et), unit), 'P': quantity_label(Decimal(ppu), unit)}, family)
            for index, (family, unit, et, ppu) in enumerate(FIXTURES, 51)]
    runtime = UnifiedKuma.from_profile(profile, active)
    results = {}
    for variant, question in QUERIES.items():
        candidates = [replace(row, prompt=f'{row.prompt}\n{question}\nResposta:') for row in rows]
        outcomes = runtime.write_quantities(candidates, measure)
        results[variant] = []
        for row in candidates:
            outcome = outcomes['final'][row.values['I']]
            accepted = {render_reply(text, row.values) for text in WORDING[ACTION]}
            results[variant].append({'case': asdict(row), 'result': outcome, 'exact': outcome['accepted'] is not None
                                     and outcome['accepted'] in accepted})
        print(variant, sum(row['exact'] for row in results[variant]), len(rows), flush=True)
    summary = {variant: {'exact': sum(row['exact'] for row in cases),
                         'refused': sum(row['result']['accepted'] is None for row in cases),
                         'wrong_accepted': sum(not row['exact'] and row['result']['accepted'] is not None for row in cases)}
               for variant, cases in results.items()}
    pairs = {variant: {'recovered': sum(not before['exact'] and after['exact'] for before, after in zip(results['direct'], cases, strict=True)),
                       'lost': sum(before['exact'] and not after['exact'] for before, after in zip(results['direct'], cases, strict=True))}
             for variant, cases in results.items() if variant != 'direct'}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'pairs': pairs, 'summary': summary, 'variants': results}
    write_report(output, report)
    print(summary, pairs, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

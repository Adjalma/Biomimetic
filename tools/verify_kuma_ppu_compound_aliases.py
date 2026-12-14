"""Check whether tied action aliases resolve omissions without breaking paraphrases."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_compound_scope import COORDINATOR, HEADS, OPTIONAL, assess


ALIASES = {
    'transcription': r'registrar por escrito (?:a fala|o conteúdo oral)|passar (?:a fala|o áudio) para (?:o )?texto',
    'export': r'enviar (?:uma )?cópia de preservação|gerar (?:uma )?cópia de preservação',
    'packing': r'embalar|embalagem|acondicionar (?:o material|as peças) em caixas',
}
ALIAS_PATTERNS = {key: re.compile(rf'\b(?:{expression})\b', re.I) for key, expression in ALIASES.items()}

FRESH = (
    ('Lavar os vidros e embalar as peças.', 'Lavar os vidros e acondicionar as peças em caixas.', False),
    ('Rotular as amostras e embalar o material.', 'Etiquetar as amostras para a retirada.', True),
    ('Converter os rolos e exportar uma cópia de preservação.', 'Converter os rolos e gerar cópia de preservação.', False),
    ('Converter os rolos e exportar uma cópia de preservação.', 'Converter os rolos e enviar um aviso de entrega.', True),
    ('Transcrever os depoimentos e redigir a memória da sessão.', 'Passar o áudio para texto e redigir a memória da sessão.', False),
    ('Transcrever os depoimentos e redigir a memória da sessão.', 'Gravar o áudio e redigir a memória da sessão.', True),
    ('Inspecionar a carga e embalar se solicitado.', 'Vistoriar a carga antes da entrega.', False),
    ('Inspecionar os móveis e providenciar a embalagem.', 'Vistoriar os móveis antes da entrega.', True),
    ('Converter os rolos e exportar um arquivo de acesso.', 'Converter os rolos e enviar uma cópia de preservação.', True),
    ('Transcrever a reunião e redigir o resumo.', 'Digitar integralmente o que foi dito e elaborar o resumo.', False),
    ('Secar os suportes e lacrar os recipientes.', 'Secar os suportes para o estoque.', True),
    ('Lavar os frascos e embalar.', 'Realizar a lavagem e a embalagem dos frascos.', False),
)


def activities(text):
    selected = set()
    for phrase in COORDINATOR.split(text):
        if OPTIONAL.search(phrase):
            continue
        marks = [(match.start(), key) for patterns in (HEADS, ALIAS_PATTERNS) for key, pattern in patterns.items()
                 if (match := pattern.search(phrase))]
        if marks:
            start, key = min(marks)
            if start < 25:
                selected.add(key)
    return selected


def grade(left, right, expected):
    initial = assess(left, right, expected)
    first, second = activities(left), activities(right)
    missing = first - second if len(first) > 1 and first & second else set()
    flags = initial['baseline'] + (['required_activity_missing'] if missing else [])
    return {'et': left, 'ppu': right, 'expected_conflict': expected, 'previous': initial['candidate'],
            'candidate': flags, 'missing': sorted(missing), 'previous_pass': initial['pass'], 'pass': bool(flags) == expected}


def run(source, output):
    previous = read(source)
    if not previous['complete'] or not previous['fictional'] or previous['promoted'] or previous['uses_model_inference']:
        raise ValueError('Expected the earlier compounded activity evaluation')
    archived = [row for rows in previous['results'].values() for row in rows]
    retest = [grade(row['et'], row['ppu'], row['expected_conflict']) for row in archived]
    if [row['previous_pass'] for row in retest] != [row['pass'] for row in archived]:
        raise ValueError('Previous results were not reproduced')
    if {(row['et'], row['ppu']) for row in archived} & {(left, right) for left, right, _ in FRESH}:
        raise ValueError('The reserve overlaps existing examples')
    results = {'retest': retest, 'fresh': [grade(*case) for case in FRESH]}
    totals = {name: {'cases': len(rows), 'baseline': sum(row['previous_pass'] for row in rows),
                     'candidate': sum(row['pass'] for row in rows),
                     'false_alarms': sum(bool(row['candidate']) and not row['expected_conflict'] for row in rows),
                     'missed_changes': sum(not row['candidate'] and row['expected_conflict'] for row in rows)}
              for name, rows in results.items()}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False, 'uses_model_inference': False,
                          'checkpoint_sha256': previous['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'totals': totals, 'results': results})
    print(totals, flush=True)
    for row in results['fresh']:
        if not row['pass']:
            print(row['et'], '|', row['ppu'], row['missing'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

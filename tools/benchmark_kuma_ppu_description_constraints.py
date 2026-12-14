"""Compare explicit requirement checks on archived and counterfactual ET/PPU descriptions."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_ppu_description_meta import FORM, NUMBERS, POLARITY
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


ORDERING = re.compile(
    r'\b(?:por|em|pela|pelo|segundo(?:\s+a|\s+o)?|de acordo com(?:\s+a|\s+o)?)\s+'
    r'(data de emissão|data de recebimento|data em que foram emitid[ao]s|assunto|código|número de série|'
    r'ordem alfabética)\b', re.I,
)

CONTROLS = (
    ('Ordenar registros por data de emissão', 'Ordenar registros segundo a data em que foram emitidos', False),
    ('Classificar caixas por data de recebimento', 'Classificar caixas pela data de emissão', True),
    ('Organizar registros em ordem alfabética', 'Organizar registros por ordem alfabética', False),
    ('Arquivar formulários por número de série', 'Arquivar formulários por código', True),
    ('Entregar PDF/A com índice pesquisável', 'Entregar PDF com índice pesquisável', True),
    ('Digitalizar a 600 dpi', 'Digitalizar a 300 dpi', True),
    ('Inspecionar sem desmontagem', 'Inspecionar com desmontagem', True),
    ('Limpar o depósito', 'Higienizar o depósito', False),
)


def explicit_conflicts(left, right):
    conflicts = []
    left, right = left.casefold(), right.casefold()
    for name, pattern in (('format', FORM), ('number', NUMBERS), ('condition', POLARITY), ('ordering', ORDERING)):
        values = [pattern.findall(text) for text in (left, right)]
        if name == 'ordering':
            values = [[('data de emissão' if term.startswith('data em que foram emitid') else term) for term in group]
                      for group in values]
        if all(values) and Counter(values[0]) != Counter(values[1]):
            conflicts.append(name)
    return conflicts


def run(previous, output):
    original = read(previous)
    if not original['complete'] or not original['protect_cached']:
        raise ValueError('Expected a completed recalibration experiment')
    report = {'complete': False, 'checkpoint_sha256': original['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'promoted': False, 'arms': {}, 'controls': []}
    for arm, trials in original['arms'].items():
        scores = []
        for trial in trials:
            phases = {}
            for phase in ('previous_reserve', 'replication'):
                rows = [row for family in trial[phase]['families'] for row in family['after']['rows']]
                blocked = [{**row, 'conflicts': explicit_conflicts(row['et'], row['ppu'])}
                           for row in rows if row['accepted']]
                phases[phase] = {
                    'equivalents_before': sum(row['equivalent'] for row in blocked),
                    'equivalents_lost': sum(row['equivalent'] and bool(row['conflicts']) for row in blocked),
                    'wrong_before': sum(not row['equivalent'] for row in blocked),
                    'wrong_blocked': sum(not row['equivalent'] and bool(row['conflicts']) for row in blocked),
                    'decisions': blocked,
                }
            scores.append({'ratio': trial['ratio'], **phases})
        report['arms'][arm] = scores
    for left, right, change in CONTROLS:
        conflicts = explicit_conflicts(left, right)
        report['controls'].append({'et': left, 'ppu': right, 'expected_conflict': change, 'conflicts': conflicts,
                                   'exact': bool(conflicts) == change})
    report['complete'] = True
    write_report(output, report)
    for name, rows in report['arms'].items():
        print(name, [(row['ratio'], row['replication']['equivalents_lost'], row['replication']['wrong_blocked'])
                     for row in rows], flush=True)
    print('Controls', sum(row['exact'] for row in report['controls']), '/', len(CONTROLS), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('previous', type=Path)
    parser.add_argument('output', type=Path)
    run(**vars(parser.parse_args()))

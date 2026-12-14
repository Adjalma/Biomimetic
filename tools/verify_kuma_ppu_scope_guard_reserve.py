"""Test explicit requirement checks against the fixed lexical-weight experiment."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_ppu_description_constraints import explicit_conflicts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


ACTION = {
    'transcription': r'transcrever|transcrição', 'drafting': r'redigir|redação',
    'conversion': r'conversão|converter', 'cataloging': r'catalogar|catalogação',
    'indexing': r'indexar|indexação', 'renaming': r'renomear|renomeação',
}
CONFLICTS = {frozenset(pair) for pair in (('transcription', 'drafting'), ('conversion', 'cataloging'),
                                          ('indexing', 'renaming'))}
PATTERNS = {action: re.compile(rf'\b(?:{expression})\b', re.I) for action, expression in ACTION.items()}

RESERVE = (
    ('Transcrição da entrevista gravada', 'Redigir um novo relato da entrevista gravada', True),
    ('Converter gravações de teste para MP4', 'Catalogar as gravações de teste em MP4', True),
    ('Indexação das plantas por número de série', 'Renomear as plantas pelo número de série', True),
    ('Transcrever os depoimentos', 'Produzir a transcrição dos depoimentos registrados', False),
    ('Conversão dos vídeos do acervo em MP4', 'Converter os vídeos do acervo para MP4', False),
    ('Indexar desenhos por assunto', 'Executar a indexação dos desenhos por assunto', False),
    ('Conversão das fitas em MP4 e catalogação por data', 'Catalogar por data e converter as fitas em MP4', False),
    ('Transcrever as sessões e redigir um sumário', 'Redigir um sumário das sessões', True),
    ('Indexação dos mapas por código', 'Organizar os mapas por código no catálogo', False),
    ('Transcrição do relato em áudio', 'Produzir a ata da reunião a partir do relato em áudio', True),
    ('Exportar cada gravação em MP4 mantendo a sequência', 'Catalogação das gravações em MP4 mantendo a sequência', True),
    ('Digitalizar imagens a 600 dpi', 'Digitalizar imagens a 300 dpi', True),
)


def action_conflict(left, right):
    et = {key for key, pattern in PATTERNS.items() if pattern.search(left)}
    ppu = {key for key, pattern in PATTERNS.items() if pattern.search(right)}
    if len(et) == len(ppu) == 1 and frozenset(et | ppu) in CONFLICTS:
        return ['activity']
    return []


def run(source, output):
    previous = read(source)
    if not previous['complete'] or previous['promoted'] or not previous['thresholds_unchanged']:
        raise ValueError('Expected the fixed lexical-weight evaluation')
    rows = []
    archived_pairs = set()
    for arm, splits in previous['results'].items():
        for split, trials in splits.items():
            trial, = [entry for entry in trials if entry['scale'] == .75]
            for row in trial['changed']:
                if not row['adjusted']:
                    continue
                left, right = row['et'], row['ppu']
                archived_pairs.add((left, right))
                numeric = explicit_conflicts(left, right)
                goals = action_conflict(left, right)
                rows.append({'arm': arm, 'split': split, **row, 'explicit_conflicts': numeric, 'activity_conflict': goals,
                             'blocked': bool(numeric or goals)})
    reserve = []
    for left, right, expected in RESERVE:
        if (left, right) in archived_pairs:
            raise ValueError('Reserve overlaps the existing evaluation')
        basic = explicit_conflicts(left, right)
        action = action_conflict(left, right)
        reserve.append({'et': left, 'ppu': right, 'expected_conflict': expected, 'explicit_conflicts': basic,
                        'activity_conflict': action, 'pass': expected == bool(basic or action)})
    summary = {}
    for arm in previous['results']:
        summary[arm] = {}
        for split in ('fresh', 'retention'):
            subset = [row for row in rows if row['arm'] == arm and row['split'] == split]
            summary[arm][split] = {'recoveries': sum(row['equivalent'] for row in subset),
                                   'incorrect': sum(not row['equivalent'] for row in subset),
                                   'recoveries_blocked': sum(row['equivalent'] and row['blocked'] for row in subset),
                                   'incorrect_blocked': sum(not row['equivalent'] and row['blocked'] for row in subset)}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'retrospective_scaling': .75,
              'checkpoint_sha256': previous['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'summary': summary, 'retrospective': rows, 'reserve': reserve, 'reserved_passed': sum(row['pass'] for row in reserve)}
    write_report(output, report)
    print(summary, report['reserved_passed'], len(reserve), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

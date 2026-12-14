"""Attribute reviewed synthetic interval mismatches to the changed requirement."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


REVIEW = (
    ('Medir o volume na entrada do tanque em intervalos de 1 hora e 20 minutos.', 'local', 'saída do tanque', 'entrada do tanque'),
    ('Medir o volume na saída do tanque a cada 1 hora e 30 minutos.', 'frequencia', '80 minutos', '1 hora e 30 minutos'),
    ('Medir a pressão na saída do tanque a cada 4800 segundos.', 'grandeza', 'volume', 'pressão'),
    ('Descartar amostras da caixa de inspeção em intervalos de 2,5 horas.', 'atividade', 'Recolher', 'Descartar'),
    ('Coletar amostras na caixa de inspeção por 2,5 horas.', 'frequencia', 'a cada 150 minutos', 'por 2,5 horas'),
    ('Coletar amostras do tanque de reserva a cada 2 horas e 30 minutos.', 'local', 'caixa de inspeção', 'tanque de reserva'),
    ('Filmar o painel a cada 10 minutos durante o teste.', 'atividade', 'Fotografar', 'Filmar'),
    ('Fotografar o painel em intervalos de 10 minutos após o teste.', 'condicao', 'durante o teste', 'após o teste'),
    ('Fotografar o painel somente uma vez, em até 10 minutos.', 'frequencia', 'a cada 600 segundos', 'somente uma vez'),
    ('Anotar o fechamento da válvula a cada 105 minutos.', 'atividade', 'abertura', 'fechamento'),
    ('Anotar a abertura da válvula a cada 115 minutos.', 'frequencia', '1 hora e 45 minutos', '115 minutos'),
    ('Deixar de registrar a abertura da válvula a cada 105 minutos.', 'condicao', 'Registrar', 'Deixar de registrar'),
    ('Checar a posição do indicador a cada 90 minutos.', 'grandeza', 'cor', 'posição'),
    ('Trocar o indicador a cada 1,5 hora.', 'atividade', 'Conferir', 'Trocar'),
    ('Verificar a cor do indicador em intervalos de 90 minutos ou 2 horas.', 'frequencia', '5400 segundos', '90 minutos ou 2 horas'),
    ('Aferir a vibração do motor a cada 3 minutos durante o desligamento.', 'condicao', 'durante a partida', 'durante o desligamento'),
    ('Aferir o ruído do motor em intervalos de 3 minutos durante a partida.', 'grandeza', 'vibração', 'ruído'),
    ('Aferir a vibração do motor em intervalos de 3 a 5 minutos durante a partida.', 'frequencia', '180 segundos', '3 a 5 minutos'),
)


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected an interval report from the active Kuma version')
    annotations = {text: (field, original, replacement) for text, field, original, replacement in REVIEW}
    arms = {}
    findings = {}
    for name, arm in prior['arms'].items():
        negatives = [row for row in arm['held']['rows'] if not row['equivalent']]
        if len(negatives) != len(annotations) or {row['ppu'] for row in negatives} != set(annotations):
            raise ValueError('The annotation set must match all and only the scope changes')
        errors = Counter()
        for row in negatives:
            field, before, after = annotations[row['ppu']]
            if before not in row['et'] or after not in row['ppu']:
                raise ValueError(f'Review evidence did not match the source for {row["ppu"]}')
            if row['require_comparable']:
                errors[field] += 1
                item = findings.setdefault(row['ppu'], {'field': field, 'et': row['et'], 'ppu': row['ppu'],
                                                        'before': before, 'after': after, 'accepted_by': []})
                item['accepted_by'].append(name)
        if sum(errors.values()) != arm['held']['require_comparable']['false_equivalences']:
            raise ValueError(f'Counts do not reconcile with the prior run for {name}')
        arms[name] = {'counts': dict(errors), 'scope_changes_accepted': sum(errors.values())}
    examples = sorted(findings.values(), key=lambda row: (-len(row['accepted_by']), row['field'], row['ppu']))
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'reviewed_controls': len(REVIEW), 'arms': arms,
              'unique_scope_errors': len(examples), 'unanimous_scope_errors': sum(len(row['accepted_by']) == len(arms)
                                                                                 for row in examples),
              'examples': examples}
    write_report(output, report)
    print('Unique errors', report['unique_scope_errors'], 'unanimous', report['unanimous_scope_errors'], flush=True)
    for name, arm in arms.items():
        print(name, arm['counts'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

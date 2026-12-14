"""Check explicit activity and measurement conflicts on fictional PPU descriptions."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


TERMS = {
    'quantity': {
        'volume': r'volume|volumétric[oa]', 'pressure': r'pressão', 'flow': r'vazão',
        'temperature': r'temperatura', 'vibration': r'vibração', 'sound': r'ruído',
        'color': r'cor|coloração', 'position': r'posição',
    },
    'activity': {
        'open': r'abertura|abrir', 'close': r'fechamento|fechar',
        'measure': r'medir|medição|aferir|aferição|mensurar',
        'inspect': r'inspecionar|inspeção|checagem|conferir|checar|verificar|vistoria',
        'replace': r'trocar|substituir|substituição', 'collect': r'coletar|coleta|recolher',
        'discard': r'descartar|descarte', 'photograph': r'fotografar|fotografia|foto', 'film': r'filmar|filmagem',
    },
}
PATTERNS = {field: {key: re.compile(rf'\b(?:{pattern})\b', re.I) for key, pattern in terms.items()}
            for field, terms in TERMS.items()}
ACTION_CONFLICTS = {frozenset(pair) for pair in (('open', 'close'), ('inspect', 'replace'),
                                                 ('collect', 'discard'), ('photograph', 'film'))}


def marked(text, field):
    return {key: match[0] for key, pattern in PATTERNS[field].items() if (match := pattern.search(text))}


def conflicts(left, right):
    result = []
    for field in PATTERNS:
        first, second = marked(left, field), marked(right, field)
        old = set(first) - set(second)
        new = set(second) - set(first)
        # Multiple distinct hints leave the association for review. Shared terms
        # elsewhere in the sentence can refer to a different action or quantity.
        if len(old) != 1 or len(new) != 1:
            continue
        if field == 'quantity' and (len(first) != 1 or len(second) != 1):
            continue
        if field == 'activity' and frozenset(old | new) not in ACTION_CONFLICTS:
            continue
        result.append({'field': field, 'et': first[next(iter(old))], 'ppu': second[next(iter(new))]})
    return result


HELD = (
    ('Medir a pressão a cada 45 minutos no posto de ensaio.',
     'Aferir a pressão no posto de ensaio em intervalos de 2700 segundos.',
     'Aferir o volume no posto de ensaio em intervalos de 2700 segundos.', 'quantity'),
    ('Registrar a abertura da gaveta de amostras.',
     'Anotar o instante de abrir a gaveta de amostras.',
     'Anotar o instante de fechar a gaveta de amostras.', 'activity'),
    ('Checar a posição do marcador no quadro de ensaio.',
     'Verificar a posição do marcador no quadro de ensaio.',
     'Verificar a cor do marcador no quadro de ensaio.', 'quantity'),
    ('Inspecionar a moldura do indicador no fim do turno.',
     'Fazer a vistoria da moldura do indicador no fim do turno.',
     'Substituir a moldura do indicador no fim do turno.', 'activity'),
    ('Coletar amostras do filtro durante a conferência.',
     'Fazer a coleta de amostras do filtro durante a conferência.',
     'Fazer o descarte de amostras do filtro durante a conferência.', 'activity'),
    ('Fotografar a chapa após cada ensaio.',
     'Fazer uma fotografia da chapa ao fim de cada ensaio.',
     'Fazer a filmagem da chapa ao fim de cada ensaio.', 'activity'),
    ('Aferir a vibração no suporte durante a parada.',
     'Medir a vibração no suporte durante a parada.',
     'Medir o ruído no suporte durante a parada.', 'quantity'),
    ('Medir a vazão no retorno do circuito a cada 6 minutos.',
     'Mensurar a vazão a cada 360 segundos no retorno do circuito.',
     'Mensurar a temperatura a cada 360 segundos no retorno do circuito.', 'quantity'),
)
AMBIGUOUS = (
    ('Registrar pressão e volume na entrada.', 'Registrar pressão e vazão na entrada.'),
    ('Inspecionar o medidor.', 'Registrar o que aconteceu com o medidor.'),
    ('Fotografar e filmar a etapa.', 'Filmar a etapa.'),
)


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the interval guard report for the active model')
    arms = {}
    known_pairs = set()
    for name, trial in prior['arms'].items():
        phases = {}
        for phase, value in trial.items():
            reviewed = []
            for row in value['rows']:
                known_pairs.add((row['et'], row['ppu']))
                disagreements = conflicts(row['et'], row['ppu'])
                if row['require_comparable'] and disagreements:
                    reviewed.append({'et': row['et'], 'ppu': row['ppu'], 'equivalent': row['equivalent'],
                                     'conflicts': disagreements})
            lost = sum(row['equivalent'] for row in reviewed)
            old = value['require_comparable']
            phases[phase] = {'newly_blocked': reviewed, 'lost_equivalents': lost,
                             'false_equivalences_before': old['false_equivalences'],
                             'false_equivalences_after': old['false_equivalences'] - (len(reviewed) - lost)}
        arms[name] = phases
    held = []
    for left, positive, negative, field in HELD:
        if (left, positive) in known_pairs or (left, negative) in known_pairs:
            raise ValueError('The reserved cases were reused from a previous experiment')
        equivalent = conflicts(left, positive)
        mismatch = conflicts(left, negative)
        held.append({'et': left, 'equivalent': positive, 'change': negative, 'expected_field': field,
                     'equivalent_conflicts': equivalent, 'change_conflicts': mismatch,
                     'pass': not equivalent and any(signal['field'] == field for signal in mismatch)})
    ambiguous = [{'et': a, 'ppu': b, 'conflicts': conflicts(a, b)} for a, b in AMBIGUOUS]
    result = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'held': held, 'passed': sum(row['pass'] for row in held),
              'ambiguous': ambiguous, 'arms': arms}
    write_report(output, result)
    print(f"New checks: {result['passed']}/{len(held)}. Ambiguous flagged: {sum(bool(row['conflicts']) for row in ambiguous)}.")
    for name, trial in arms.items():
        print(name, {part: (entry['false_equivalences_before'], entry['false_equivalences_after'], entry['lost_equivalents'])
                     for part, entry in trial.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

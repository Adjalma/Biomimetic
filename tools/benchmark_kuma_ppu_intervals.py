"""Check whether literal interval normalization recovers otherwise identical requirements."""

from argparse import ArgumentParser
from decimal import Decimal
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_ppu_description import normalized
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


NUMBER = r'[0-9]{1,5}(?:,[0-9]{1,3})?'
TIME = re.compile(
    rf'(?<!\w)(?P<kind>a cada|em intervalos de) (?P<amount>{NUMBER}) '
    r'(?P<unit>horas?|minutos?|segundos?)\b'
    rf'(?: e (?P<extra>{NUMBER}) (?P<extra_unit>minutos?|segundos?)\b)?', re.I,
)
AMBIGUOUS_TAIL = re.compile(r'^\s*(?:ou\b|e\s+\d|a\s+\d|até\s+\d|[-–/]\s*\d)', re.I)
UNIT_SECONDS = {'hora': 3600, 'minuto': 60, 'segundo': 1}


def canonical_interval(text):
    """Return a comparison key for one explicit positive recurrence interval."""
    spaced = ' '.join(text.split()).casefold()
    matches = list(TIME.finditer(spaced))
    if len(matches) != 1:
        return None
    match, = matches
    if AMBIGUOUS_TAIL.search(spaced[match.end():]):
        return None
    unit = UNIT_SECONDS[match['unit'].removesuffix('s')]
    amount = Decimal(match['amount'].replace(',', '.'))
    total = amount * unit
    if match['extra']:
        extra_unit = UNIT_SECONDS[match['extra_unit'].removesuffix('s')]
        extra = Decimal(match['extra'].replace(',', '.'))
        if unit <= extra_unit or not 0 < extra * extra_unit < unit or amount != amount.to_integral_value():
            return None
        total += extra * extra_unit
    if not 0 < total <= 7 * 24 * 3600:
        return None
    # Keep the wording to either side of the interval, including negations and limits.
    return spaced[:match.start()], total, spaced[match.end():]


def equivalent(left, right):
    if normalized(left) == normalized(right):
        return True
    return (key := canonical_interval(left)) is not None and key == canonical_interval(right)


EQUIVALENTS = (
    ('Medir a vazão a cada 75 minutos.', 'Medir a vazão a cada 1 hora e 15 minutos.'),
    ('Inspecionar painéis a cada 90 minutos.', 'Inspecionar painéis a cada 1,5 horas.'),
    ('Checar pressão a cada 120 segundos.', 'Checar pressão a cada 2 minutos.'),
    ('Registrar a temperatura em intervalos de 30 minutos.', 'Registrar a temperatura a cada 0,5 hora.'),
    ('Medir a umidade a cada 90 segundos no depósito.', 'Medir a umidade a cada 1 minuto e 30 segundos no depósito.'),
    ('Atualizar o relatório a cada 24 horas.', 'Atualizar o relatório em intervalos de 1440 minutos.'),
    ('Verificar o nível do reservatório a cada 45 minutos.', 'Verificar o nível do reservatório em intervalos de 2700 segundos.'),
    ('Checar lacres em intervalos de 3 horas e 20 minutos no turno da manhã.',
     'Checar lacres a cada 200 minutos no turno da manhã.'),
    ('Registrar a tensão a cada 15 minutos durante o ensaio.',
     'Registrar a tensão a cada 900 segundos durante o ensaio.'),
    ('Inspecionar válvulas a cada 10 minutos.', 'Inspecionar válvulas a cada 10 minutos.'),
)
CONTROLS = (
    ('Medir a vazão a cada 75 minutos.', 'Medir a vazão a cada 1 hora e 30 minutos.'),
    ('Inspecionar painéis a cada 90 minutos.', 'Inspecionar painéis em até 1,5 hora.'),
    ('Registrar a temperatura a cada 30 minutos.', 'Registrar a temperatura por 30 minutos.'),
    ('Medir a umidade a cada 90 segundos no depósito.', 'Medir a umidade a cada 1 minuto e 30 segundos na doca.'),
    ('Atualizar o relatório a cada 24 horas.', 'Excluir o relatório a cada 1440 minutos.'),
    ('Verificar o nível do reservatório a cada 45 minutos.', 'Verificar o nível do reservatório a cada 2700 segundos ou 1 hora.'),
    ('Checar lacres a cada 200 minutos no turno da manhã.', 'Checar lacres a cada 3 horas e 20 minutos no turno da noite.'),
    ('Registrar a tensão a cada 15 minutos.', 'Não registrar a tensão a cada 900 segundos.'),
    ('Inspecionar válvulas a cada 10 minutos.', 'Inspecionar válvulas a cada 600 segundos e revisar a cada 20 minutos.'),
    ('Limpar a grelha a cada 25 minutos.', 'Limpar a grelha a cada 25 minutos a 45 minutos.'),
    ('Inspecionar painéis a cada 90 minutos.', 'Inspecionar painéis a cada 1,5 horas e 0 minutos.'),
    ('Medir a pressão a cada 120 minutos.', 'Medir a pressão a cada 1 hora e 60 minutos.'),
    ('Checar lacres a cada 24 horas.', 'Checar lacres a cada 1 dia útil.'),
    ('Medir a vazão a cada 75 minutos.', 'Medir a vazão em frequência não confirmada.'),
)


def run(profile, curriculum, output):
    settings, prior = map(read, (profile, curriculum))
    if prior['checkpoint_sha256'] != settings['checkpoint_sha256'] or not prior['complete']:
        raise ValueError('Expected the PPU retention corpus for the active version')
    rows = [row for family in prior['partitions']['earlier'] for row in family]
    previous = [{'et': left, 'ppu': right, 'expected': label, 'baseline': normalized(left) == normalized(right),
                 'after': equivalent(left, right)} for left, right, label in rows]
    cases = [{'et': left, 'ppu': right, 'expected': label, 'baseline': normalized(left) == normalized(right),
              'after': equivalent(left, right)}
             for label, pairs in ((True, EQUIVALENTS), (False, CONTROLS)) for left, right in pairs]
    false_equivalences = sum(not row['expected'] and row['after'] for row in cases)
    changed = [row for row in previous if row['baseline'] != row['after']]
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(curriculum),
              'complete': True, 'promoted': False, 'cases': cases, 'retention_cases': len(previous),
              'retention_changes': changed, 'false_equivalences': false_equivalences,
              'equivalents_before': sum(row['expected'] and row['baseline'] for row in cases),
              'equivalents_after': sum(row['expected'] and row['after'] for row in cases)}
    write_report(output, report)
    print(f"Recurring intervals: {report['equivalents_before']} -> {report['equivalents_after']} of {len(EQUIVALENTS)}. "
          f"False equivalences: {false_equivalences}/{len(CONTROLS)}. Retention changes: {len(changed)}/{len(previous)}.")


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'curriculum', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

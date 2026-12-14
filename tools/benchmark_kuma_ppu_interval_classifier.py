"""Measure a frozen description classifier with interval-normalized features."""

from argparse import ArgumentParser
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import evaluate
from tools.benchmark_kuma_ppu_description_meta import encode, labels, probabilities
from tools.benchmark_kuma_ppu_intervals import canonical_interval
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = (
    ('Aferir o volume na saída do tanque a cada 80 minutos.',
     ('Medir o volume na saída do tanque em intervalos de 1 hora e 20 minutos.',
      'Verificar a quantidade volumétrica na saída do tanque a cada 4800 segundos.'),
     ('Medir o volume na entrada do tanque em intervalos de 1 hora e 20 minutos.',
      'Medir o volume na saída do tanque a cada 1 hora e 30 minutos.',
      'Medir a pressão na saída do tanque a cada 4800 segundos.')),
    ('Recolher amostras da caixa de inspeção a cada 150 minutos.',
     ('Coletar amostras da caixa de inspeção a cada 2,5 horas.',
      'Fazer a coleta de amostras na caixa de inspeção em intervalos de 2 horas e 30 minutos.'),
     ('Descartar amostras da caixa de inspeção em intervalos de 2,5 horas.',
      'Coletar amostras na caixa de inspeção por 2,5 horas.',
      'Coletar amostras do tanque de reserva a cada 2 horas e 30 minutos.')),
    ('Fotografar o painel a cada 600 segundos durante o teste.',
     ('Registrar uma foto do painel em intervalos de 10 minutos durante o teste.',
      'Produzir uma fotografia do painel a cada 10 minutos durante o ensaio.'),
     ('Filmar o painel a cada 10 minutos durante o teste.',
      'Fotografar o painel em intervalos de 10 minutos após o teste.',
      'Fotografar o painel somente uma vez, em até 10 minutos.')),
    ('Registrar a abertura da válvula em intervalos de 1 hora e 45 minutos.',
     ('Anotar a abertura da válvula a cada 105 minutos.',
      'Lançar o registro da abertura da válvula a cada 6300 segundos.'),
     ('Anotar o fechamento da válvula a cada 105 minutos.',
      'Anotar a abertura da válvula a cada 115 minutos.',
      'Deixar de registrar a abertura da válvula a cada 105 minutos.')),
    ('Conferir a cor do indicador a cada 5400 segundos.',
     ('Checar a cor do indicador em intervalos de 1,5 hora.',
      'Verificar a coloração do indicador a cada 90 minutos.'),
     ('Checar a posição do indicador a cada 90 minutos.',
      'Trocar o indicador a cada 1,5 hora.',
      'Verificar a cor do indicador em intervalos de 90 minutos ou 2 horas.')),
    ('Medir a vibração do motor a cada 180 segundos durante a partida.',
     ('Aferir a vibração do motor em intervalos de 3 minutos durante a partida.',
      'Fazer uma medição da vibração do motor a cada 3 minutos enquanto ele é ligado.'),
     ('Aferir a vibração do motor a cada 3 minutos durante o desligamento.',
      'Aferir o ruído do motor em intervalos de 3 minutos durante a partida.',
      'Aferir a vibração do motor em intervalos de 3 a 5 minutos durante a partida.')),
)


def scope_holdout():
    from tools.benchmark_kuma_ppu_interval_veto import constraint
    from tools.benchmark_kuma_ppu_scope_cues import conflicts

    families = (
        ('Checar a pressão na bomba leste a cada 2 horas.',
         ('Conferir a pressão da bomba leste em intervalos de 120 minutos.',
          'Checar a pressão na bomba leste a cada 7200 segundos.'),
         ('Checar o volume na bomba leste a cada 120 minutos.',
          'Checar a pressão na bomba oeste a cada 120 minutos.',
          'Checar a pressão na bomba leste a cada 150 minutos.')),
        ('Inspecionar o indicador do tanque a cada 360 segundos.',
         ('Fazer a vistoria do indicador do tanque em intervalos de 6 minutos.',
          'Verificar o indicador do tanque a cada 6 minutos.'),
         ('Substituir o indicador do tanque a cada 6 minutos.',
          'Verificar o indicador da caldeira a cada 6 minutos.',
          'Verificar o indicador do tanque por 6 minutos.')),
        ('Registrar a abertura do portão lateral a cada 35 minutos.',
         ('Anotar a abertura do portão lateral em intervalos de 2100 segundos.',
          'Registrar a abertura do portão lateral a cada 2100 segundos.'),
         ('Registrar o fechamento do portão lateral a cada 2100 segundos.',
          'Registrar a abertura do portão principal a cada 2100 segundos.',
          'Registrar a abertura do portão lateral a cada 40 minutos.')),
        ('Medir a vazão do canal interno a cada 4 minutos durante a inspeção.',
         ('Aferir a vazão do canal interno em intervalos de 240 segundos durante a inspeção.',
          'Medir a vazão do canal interno a cada 240 segundos durante a vistoria.'),
         ('Medir a temperatura do canal interno a cada 240 segundos durante a inspeção.',
          'Medir a vazão do canal interno a cada 240 segundos após a inspeção.',
          'Medir a vazão do canal interno a cada 240 segundos ou 3 minutos.')),
        ('Fotografar o lacre a cada 50 minutos no galpão quatro.',
         ('Fazer uma fotografia do lacre em intervalos de 3000 segundos no galpão quatro.',
          'Registrar uma foto do lacre a cada 3000 segundos no galpão quatro.'),
         ('Filmar o lacre a cada 3000 segundos no galpão quatro.',
          'Fotografar o lacre a cada 3000 segundos no galpão cinco.',
          'Fotografar o lacre em intervalos de 50 a 60 minutos no galpão quatro.')),
        ('Recolher amostras do decantador a cada 2 horas e 10 minutos.',
         ('Coletar amostras do decantador em intervalos de 130 minutos.',
          'Fazer a coleta de amostras do decantador a cada 7800 segundos.'),
         ('Descartar amostras do decantador a cada 130 minutos.',
          'Coletar amostras do compartimento de mistura a cada 130 minutos.',
          'Coletar amostras do decantador em intervalos de 110 minutos.')),
    )
    return families, constraint, conflicts


def project(rows):
    converted, comparable = [], []
    for left, right, label in rows:
        original = left, right, label
        first, second = canonical_interval(left), canonical_interval(right)
        if first is None or second is None:
            converted.append(original)
            comparable.append(None)
            continue
        comparable.append(first[1] == second[1])
        converted.append(tuple(f'{prefix}a cada {format(seconds.normalize(), "f").replace(".", ",")} segundos{suffix}'
                               for prefix, seconds, suffix in (first, second)) + (label,))
    return converted, comparable


def measure(model, source, projected, compatible, threshold, batch):
    baseline = probabilities(model, batch(source))
    reencoded = probabilities(model, batch(projected))
    rows = []
    for (left, right, expected), raw, adjusted, match in zip(source, baseline, reencoded, compatible, strict=True):
        rows.append({'et': left, 'ppu': right, 'equivalent': expected, 'comparable_interval': match,
                     'baseline_score': raw, 'normalized_score': adjusted, 'baseline': raw > threshold,
                     'normalized': (adjusted > threshold and match) if match is not None else False,
                     'hybrid': adjusted > threshold if match is True else raw > threshold if match is None else False})
    return {**{key: evaluate(rows, [row[key] for row in rows]) for key in ('baseline', 'normalized', 'hybrid')},
            'rows': rows}


def run(profile, source, curriculum, output, *, scope=False):
    settings, report, prior = map(read, (profile, source, curriculum))
    if not report['complete'] or report['checkpoint_sha256'] != settings['checkpoint_sha256'] or (
            report['source_sha256'] != file_hash(curriculum)):
        raise ValueError('Expected the matched frozen description classifiers')
    families, constraint, conflicts = scope_holdout() if scope else (FAMILIES, None, None)
    held = [row for family in labels(families) for row in family]
    previous = [row for family in prior['partitions']['earlier'] for row in family]
    evaluations = {'held': (held, *project(held)), 'retention': (previous, *project(previous))}
    if scope:
        known = {text.casefold() for family in FAMILIES for text in (family[0], *family[1], *family[2])}
        known |= {text.casefold() for name, partition in prior['partitions'].items()
                  for family in ([partition] if name == 'calibration' else partition)
                  for a, b, _ in family for text in (a, b)}
        if any(text.casefold() in known for a, b, _ in held for text in (a, b)):
            raise ValueError('Fresh scope evaluation overlaps an earlier family')
        evaluations = {key: (rows, rows, [None] * len(rows)) for key, (rows, _, _) in evaluations.items()}
    texts = {text for original, projection, _ in evaluations.values() for rows in (original, projection)
             for left, right, _ in rows for text in (left, right)}
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    result = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'families': len(families), 'arms': {}}
    if scope:
        result['scope_holdout'] = True
    for name, arm in report['arms'].items():
        path = source.with_name(f'{name}.pt')
        if file_hash(path) != arm['weights_sha256']:
            raise ValueError(f'Unexpected archived head for {name}')
        state = torch.load(path, weights_only=True, map_location='cpu')
        model = nn.Linear(state['state']['weight'].shape[1], 1)
        model.load_state_dict(state['state'], strict=True)
        studies = {key: measure(model, *data, state['threshold'], batch) for key, data in evaluations.items()}
        if scope:
            for phase in studies.values():
                phase.pop('normalized')
                phase.pop('hybrid')
                for row in phase['rows']:
                    for key in ('normalized_score', 'comparable_interval', 'normalized', 'hybrid'):
                        row.pop(key)
                    row['interval_constraint'] = constraint(row['et'], row['ppu'])
                    row['scope_conflicts'] = conflicts(row['et'], row['ppu'])
                    row['frequency_guard'] = row['baseline'] and row['interval_constraint'] in ('no_interval', 'same_interval')
                    row['combined_guard'] = row['frequency_guard'] and not row['scope_conflicts']
                for mode in ('frequency_guard', 'combined_guard'):
                    phase[mode] = evaluate(phase['rows'], [row[mode] for row in phase['rows']])
        if studies['retention']['baseline'] != {metric: arm['retention_before'][metric]
                                               for metric in studies['retention']['baseline']}:
            raise ValueError(f'Original retention benchmark did not reproduce for {name}')
        result['arms'][name] = studies
        print(name, {part: {mode: (metrics['accepted_equivalents'], metrics['false_equivalences'])
                           for mode, metrics in values.items() if mode != 'rows'} for part, values in studies.items()}, flush=True)
    write_report(output, result)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'curriculum', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--scope', action='store_true')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

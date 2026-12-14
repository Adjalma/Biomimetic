"""Select smaller ET/PPU adaptation updates against retained scope decisions."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import encode, measure, update
from tools.train_kuma_ppu_requirement_match import counts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RATES = (0., .02, .05, .10, .20)
CALIBRATION_SUPPORT = (
    ('Conferir o cadastro do inventário de caixas', 'Inventariar novos tipos de caixa'),
    ('Converter mapas para arquivos digitais a 600 dpi', 'Digitalizar mapas em 450 dpi'),
    ('Colocar as matrizes em embalagens de material neutro', 'Acondicionar matrizes em embalagens metalizadas'),
)


def survived(before, after):
    return all((not row['equivalent'] or not row['accepted'] or measured['accepted'])
               and (row['equivalent'] or row['accepted'] or not measured['accepted'])
               for row, measured in zip(before['rows'], after['rows'], strict=True))


def outcomes(model, threshold, queries, support, known, rates):
    baseline = measure(model, *known, threshold)
    results = {}
    for rate in rates:
        cases = []
        for (rows, batch), examples in zip(queries, support, strict=True):
            adapted = deepcopy(model)
            if rate:
                update(adapted, examples, rate)
            recall = measure(adapted, *known, threshold)
            cases.append({'result': measure(adapted, rows, batch, threshold), 'retention': recall,
                          'retained': survived(baseline, recall)})
        results[rate] = {'summary': counts([row['result'] for row in cases]), 'cases': cases,
                         'retained_all': all(row['retained'] for row in cases),
                         'worst_retention_errors': max(row['retention']['false_equivalences'] for row in cases)}
    return results


def run(profile, prior, output):
    settings, source = read(profile), read(prior)
    if not source['complete'] or source['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('The expanded curriculum must match the active checkpoint')
    partitions = source['partitions']
    calibration = [partitions['calibration'][i:i + 5] for i in range(0, len(partitions['calibration']), 5)]
    earlier = [row for family in partitions['earlier'] for row in family]
    # Keep one set to choose the rate and another to test retention after that choice.
    selection_controls = [row for family in partitions['earlier'][:6] for row in family]
    retention = [row for family in partitions['earlier'][6:] for row in family]
    adaptation = [[(rows[0][0], p, True), (rows[0][0], n, False)]
                  for rows, (p, n) in zip(calibration, CALIBRATION_SUPPORT, strict=True)]
    blocks = [*calibration, *adaptation, *partitions['reserved'], *partitions['support'], earlier]
    all_pairs = {(left, right) for group in blocks for left, right, _ in group}
    if len(all_pairs) != sum(map(len, blocks)):
        raise ValueError('Adaptation and query examples overlap')
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    texts = {text for pair in all_pairs for text in pair}
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}
    report = {'complete': False, 'promoted': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
              'source_sha256': file_hash(prior), 'rates': RATES, 'arms': {}, 'calibration_support': adaptation,
              'selection_controls': len(selection_controls), 'reserved_retention_cases': len(retention)}
    for name, record in source['arms'].items():
        path = prior.with_name(f'{name}.pt')
        if file_hash(path) != record['weights_sha256']:
            raise ValueError(f'Classifier changed: {name}')
        state = torch.load(path, weights_only=True, map_location='cpu')
        threshold = state['threshold']
        model = nn.Linear(state['state']['weight'].shape[1], 1)
        model.load_state_dict(state['state'], strict=True)

        def batch(rows):
            return encode(rows, vectors, True, requirements=state['ordering_feature'])

        calibration_outcomes = outcomes(model, threshold, [(rows, batch(rows)) for rows in calibration],
                                        [batch(rows) for rows in adaptation],
                                        (selection_controls, batch(selection_controls)), RATES)
        passing = [rate for rate, result in calibration_outcomes.items() if result['retained_all']
                   and result['summary']['false_equivalences'] == 0 and result['summary']['accepted_equivalents']
                   > calibration_outcomes[0.]['summary']['accepted_equivalents']]
        selected = max(passing, key=lambda rate: (calibration_outcomes[rate]['summary']['accepted_equivalents'], -rate),
                       default=0.)
        queries = [(rows, batch(rows)) for rows in partitions['reserved']]
        support = [batch(rows) for rows in partitions['support']]
        held = outcomes(model, threshold, queries, support, (retention, batch(retention)), RATES)
        exact = outcomes(model, threshold, queries, support, (earlier, batch(earlier)), (.20,))[.20]
        if (exact['summary'] != record['reserved']['after'] or exact['worst_retention_errors'] != max(
                row['false_equivalences'] for row in record['earlier_after'])):
            raise ValueError(f'The earlier adaptation did not replicate for {name}')
        report['arms'][name] = {'selected_rate': selected, 'calibration': calibration_outcomes, 'reserved': held}
        print(name, 'selected', selected, [(rate, value['summary']['accepted_equivalents'],
              value['summary']['false_equivalences'], value['worst_retention_errors'], value['retained_all'])
              for rate, value in held.items()], flush=True)
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'prior', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

"""Stress a service-local calibration with incorrect and contradictory example labels."""

from argparse import ArgumentParser
from pathlib import Path
from statistics import median

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import normalized
from tools.benchmark_kuma_ppu_description_meta import encode, probabilities
from tools.benchmark_kuma_ppu_review_calibration import HOLDOUT, assess, family_texts, score_families
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


EXTRA_REVIEWS = (
    ('Aferir as balanças utilizando massas cuja origem metrológica seja rastreável',
     'Aferir as balanças sem usar massas de referência'),
    ('Identificar os frascos com rótulos informando ano e mês de preparação',
     'Rotular os frascos informando apenas o mês de preparo'),
    ('Checar a umidade do depósito de 55 em 55 minutos',
     'Medir a umidade do depósito de 90 em 90 minutos'),
    ('Gerar arquivos PNG das fotos deixando o fundo transparente',
     'Exportar as fotografias em PNG com fundo cinza'),
    ('Realizar inspeção visual das válvulas antes de recolocá-las',
     'Inspecionar as válvulas visualmente durante a reinstalação'),
    ('Limpar o vidro dos painéis com materiais não abrasivos',
     'Limpar os painéis de vidro com pó abrasivo'),
)
MISLABELED_REVIEWS = (
    ('Fazer a calibração das balanças com massas de rastreabilidade comprovada',
     'Fazer a aferição das balanças com contrapesos sem rastreabilidade'),
    ('Informar nos rótulos dos frascos tanto o ano quanto o mês de preparo',
     'Rotular os frascos com o dia de preparo apenas'),
    ('Medir no depósito a umidade com 55 minutos entre leituras',
     'Medir a umidade no almoxarifado a cada 55 minutos'),
    ('Converter as fotos para PNG conservando o canal de transparência do fundo',
     'Converter as fotos para BMP com fundo transparente'),
    ('Fazer a inspeção visual das válvulas antes da recolocação',
     'Inspecionar visualmente as válvulas após fixá-las no lugar'),
    ('Higienizar o vidro dos painéis dispensando produtos abrasivos',
     'Limpar os painéis de vidro com esponja abrasiva'),
)


def candidate_threshold(positive, negative, fraction):
    if fraction is None or positive <= negative:
        return None
    return negative + fraction * (positive - negative)


def review_family(family, feedback, fraction, global_threshold, corroborate):
    per_example = {}
    for example, score, equivalent in feedback:
        per_example.setdefault(example, (score, set()))[1].add(equivalent)
    if any(len(labels) > 1 for _, labels in per_example.values()):
        threshold = None
    else:
        positives = [score for score, labels in per_example.values() if True in labels]
        negatives = [score for score, labels in per_example.values() if False in labels]
        minimum = 2 if corroborate else 1
        threshold = None
        if len(positives) >= minimum and len(negatives) >= minimum:
            threshold = candidate_threshold(min(positives), max(negatives), fraction)
    result = {'threshold': global_threshold if threshold is None else threshold, 'used_local': threshold is not None}
    return {**result, 'rows': [{**row, 'accepted': row['score'] > result['threshold']} for row in family['rows']]}


def trials(families, extra, noisy, fraction, threshold):
    output = {method: {} for method in ('single_pair', 'corroborated')}
    for family, (new_positive, new_negative), (wrong_negative, wrong_positive) in zip(families, extra, noisy, strict=True):
        a, b, c, d = family['positive'], family['negative'], new_positive, new_negative
        first = [('original_positive', a, True), ('original_negative', b, False)]
        second = [('second_positive', c, True), ('second_negative', d, False)]
        scenarios = {
            'clean': first,
            'swapped': [('original_positive', a, False), ('original_negative', b, True)],
            'wrong_positive': [('mislabeled_scope_change', wrong_positive, True), ('original_negative', b, False)],
            'wrong_negative': [('original_positive', a, True), ('mislabeled_equivalent', wrong_negative, False)],
            'contradiction': [*first, ('original_negative', b, True)],
        }
        for method, states in output.items():
            for scenario, observed in scenarios.items():
                corroborate = method == 'corroborated'
                additional = [row for row in second if all(row[0] != item[0] for item in observed)]
                feedback = [*observed, *additional] if corroborate else observed
                result = review_family(family, feedback, fraction, threshold, corroborate)
                states.setdefault(scenario, []).append(result)
    return {name: {scenario: aggregate(results) for scenario, results in states.items()}
            for name, states in output.items()}


def aggregate(results):
    rows = [row for result in results for row in result['rows']]
    return {'accepted_equivalents': sum(row['accepted'] and row['equivalent'] for row in rows),
            'false_equivalences': sum(row['accepted'] and not row['equivalent'] for row in rows),
            'local_thresholds': sum(result['used_local'] for result in results), 'families': results}


def consensus_threshold(positives, negatives, fraction, baseline, quorum):
    candidates = [candidate_threshold(positive, negative, fraction)
                  for positive in positives for negative in negatives]
    valid = [value for value in candidates if value is not None]
    if len(valid) < quorum:
        return baseline
    # Count invalid pairings as global decisions when aggregating thresholds.
    # A local adjustment may admit additional cases but may not reject a global acceptance.
    value = median([candidate if candidate is not None else baseline for candidate in candidates])
    return min(value, baseline)


def consensus_trials(families, extra, fraction, baseline):
    quorums = {'two_pairs': 2, 'three_pairs': 3, 'four_pairs': 4}
    results = {method: {} for method in quorums}
    for family, (extra_positive, extra_negative) in zip(families, extra, strict=True):
        scores = (family['positive'], extra_positive, family['negative'], extra_negative)
        labels = (True, True, False, False)
        # Simulate one wrong human judgment on each example. The other three
        # judgments stay correct. A review changing sides is not duplicated.
        noisy = {f'flip_{index + 1}': tuple(label != (index == position) for position, label in enumerate(labels))
                 for index in range(len(labels))}
        for method, quorum in quorums.items():
            for scenario, observed in {'clean': labels, **noisy}.items():
                positives = [score for score, label in zip(scores, observed, strict=True) if label]
                negatives = [score for score, label in zip(scores, observed, strict=True) if not label]
                threshold = consensus_threshold(positives, negatives, fraction, baseline, quorum)
                row = {'threshold': threshold, 'used_local': threshold < baseline,
                       'rows': [{**entry, 'accepted': entry['score'] > threshold} for entry in family['rows']]}
                results[method].setdefault(scenario, []).append(row)
    return {method: {scenario: aggregate(entries) for scenario, entries in rows.items()}
            for method, rows in results.items()}


def run(profile, source, calibration, output, *, consensus=False):
    settings, previous, report_calibration = map(read, (profile, source, calibration))
    if (not report_calibration['complete'] or report_calibration['source_sha256'] != file_hash(source)
            or report_calibration['checkpoint_sha256'] != settings['checkpoint_sha256']):
        raise ValueError('Expected the completed calibration for the active model')
    references = family_texts(HOLDOUT)
    extra_texts = {text for pair in (*EXTRA_REVIEWS, *MISLABELED_REVIEWS) for text in pair}
    normalized_extra = {normalized(text) for text in extra_texts}
    if ({normalized(text) for text in references} & normalized_extra
            or len(normalized_extra) != len(HOLDOUT) * 4):
        raise ValueError('The new examples overlap with evaluation or prior support')
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(references | extra_texts)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    def score_reviews(model, reviews):
        return [probabilities(model, batch([(left, positive, True), (left, negative, False)]))
                for (left, *_), (positive, negative) in zip(HOLDOUT, reviews, strict=True)]

    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(calibration),
              'families': len(HOLDOUT), 'complete': False, 'promoted': False, 'arms': {}}
    for name, metrics in previous['arms'].items():
        weights = source.with_name(f'{name}.pt')
        if file_hash(weights) != metrics['weights_sha256']:
            raise ValueError(f'Saved head changed: {name}')
        state = torch.load(weights, weights_only=True, map_location='cpu')
        model = nn.Linear(state['state']['weight'].shape[1], 1)
        model.load_state_dict(state['state'], strict=True)
        threshold = state['threshold']
        fraction = report_calibration['arms'][name]['fraction']
        families = score_families(model, HOLDOUT, batch)
        baseline = assess(families, threshold)
        extra = score_reviews(model, EXTRA_REVIEWS)
        outcomes = trials(families, extra, score_reviews(model, MISLABELED_REVIEWS), fraction, threshold)
        clean = outcomes['single_pair']['clean']
        original = report_calibration['arms'][name]['local']
        if [row for family in clean['families'] for row in family['rows']] != original['rows']:
            raise ValueError(f'Clean run did not reproduce: {name}')
        report['arms'][name] = {'global': baseline, 'outcomes': outcomes}
        if consensus:
            report['arms'][name]['consensus'] = consensus_trials(families, extra, fraction, threshold)
        print(name, {method: {scenario: (row['accepted_equivalents'], row['false_equivalences'], row['local_thresholds'])
                              for scenario, row in result.items()} for method, result in outcomes.items()}, flush=True)
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'calibration', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--consensus', action='store_true', help='Also evaluate one incorrect label among four reviews')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

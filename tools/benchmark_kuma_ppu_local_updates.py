"""Evaluate independent, service-scoped head updates on new fictional PPU families."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_continual import decisions, metrics
from tools.benchmark_kuma_ppu_description import normalized
from tools.benchmark_kuma_ppu_description_meta import encode, labels, probabilities, update
from tools.benchmark_kuma_ppu_pairwise import RESERVE
from tools.benchmark_kuma_ppu_review_calibration import HOLDOUT, family_texts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = (
    ('Inspeção de telhas por imagem térmica',
     ('Examinar as telhas com termografia', 'Inspecionar as telhas usando imagens termográficas'),
     ('Inspeção de telhas apenas com luz visível', 'Reparo de telhas com apoio de imagem térmica'),
     ('Verificar as telhas com câmera térmica', 'Verificar as telhas com câmera convencional'),
     ('Fazer inspeção termográfica das telhas', 'Pintar as telhas após uma inspeção térmica')),
    ('Organização de cartões pelo código do laboratório',
     ('Agrupar os cartões pelo identificador do laboratório', 'Organizar os cartões segundo o código de cada laboratório'),
     ('Organização de cartões pela data de recebimento', 'Organização de cartões pelo código do operador'),
     ('Ordenar os cartões utilizando o código dos laboratórios', 'Ordenar os cartões pelo código da sala'),
     ('Separar os cartões de acordo com o código do laboratório', 'Descartar cartões pelo código do laboratório')),
    ('Secagem de amostras em estufa a 42 graus Celsius',
     ('Secar as amostras na estufa ajustada para 42 graus Celsius', 'Realizar a secagem das amostras a 42 graus Celsius na estufa'),
     ('Secagem de amostras em estufa a 48 graus Celsius', 'Secagem de amostras ao ar a 42 graus Celsius'),
     ('Colocar as amostras na estufa a 42 graus Celsius para secar', 'Secar as amostras em estufa a 50 graus Celsius'),
     ('Usar a estufa a 42 graus Celsius para secar as amostras', 'Armazenar amostras em estufa a 42 graus Celsius')),
    ('Entrega de trilhas sonoras em WAV sem edição',
     ('Entregar as trilhas em WAV com o áudio original intacto', 'Fornecer as trilhas sonoras não editadas no formato WAV'),
     ('Entrega de trilhas sonoras em FLAC sem edição', 'Entrega de trilhas sonoras editadas em WAV'),
     ('Disponibilizar o áudio das trilhas em WAV sem editar', 'Disponibilizar as trilhas em MP3 sem editar'),
     ('Gerar a entrega em WAV com as trilhas sem alterações de edição', 'Fornecer trilhas em WAV depois de remover ruídos')),
    ('Selagem de embalagens após a contagem dos lacres',
     ('Selar as embalagens depois de contar os lacres', 'Fechar as embalagens com lacre após contar os lacres'),
     ('Selagem de embalagens antes da contagem dos lacres', 'Abertura de embalagens após a contagem dos lacres'),
     ('Executar a selagem das embalagens depois da contagem de lacres', 'Selar as embalagens durante a contagem dos lacres'),
     ('Fazer a selagem das embalagens só após contar os lacres', 'Etiquetar embalagens após a contagem dos lacres')),
    ('Medição da vazão na entrada do reservatório a cada 75 minutos',
     ('Medir a vazão na entrada do reservatório de 75 em 75 minutos', 'Aferir a vazão na entrada do reservatório em intervalos de 75 minutos'),
     ('Medição da vazão na saída do reservatório a cada 75 minutos', 'Medição da vazão na entrada do reservatório a cada 45 minutos'),
     ('Registrar a vazão da entrada do reservatório a intervalos de 75 minutos', 'Medir a pressão na entrada do reservatório a cada 75 minutos'),
     ('Verificar a cada 75 minutos a vazão que entra no reservatório', 'Aferir a vazão na entrada do reservatório a cada 90 minutos')),
)
RATES = (.02, .05, .1, .2)


def select(base, support, validation, threshold):
    baseline = decisions(base, validation, threshold)
    expected = validation[1].bool()
    chosen, trials = (0., base), []
    for rate in RATES:
        candidate = deepcopy(base)
        update(candidate, support, rate)
        update(candidate, support, rate)
        selected = decisions(candidate, validation, threshold)
        improves = bool((selected == expected).all()) and not torch.equal(baseline, expected)
        trials.append({'rate': rate, 'decisions': selected.tolist()})
        if improves and not chosen[0]:
            chosen = (rate, candidate)
    return chosen, {'before': baseline.tolist(), 'trials': trials}


def routed(base, local, rows, batch, threshold):
    data = decisions(base, batch, threshold)
    indices = {}
    for index, (reference, _, _) in enumerate(rows):
        if reference in local:
            indices.setdefault(reference, []).append(index)
    for reference, selected in indices.items():
        data[selected] = decisions(local[reference], (batch[0][selected], batch[1][selected]), threshold)
    return data


def select_threshold(base, support, validation, threshold):
    positive, negative = probabilities(base, support)
    validation_scores = probabilities(base, validation)
    expected = validation[1].bool().tolist()
    original = [score > threshold for score in validation_scores]
    chosen = None
    trials = []
    if positive > negative:
        for fraction in (.75, .5, .25, 0.):
            candidate = negative + fraction * (positive - negative)
            selected = [score > candidate for score in validation_scores]
            trials.append({'fraction': fraction, 'threshold': candidate, 'decisions': selected})
            if (selected == expected and original != expected
                    and (chosen is None or abs(candidate - threshold) < abs(chosen - threshold))):
                chosen = candidate
    result = threshold if chosen is None else chosen
    return result, {'support_positive': positive, 'support_negative': negative, 'before': original, 'trials': trials}


def run(profile, source, curriculum, output, *, threshold_only=False):
    settings, experiment, prior = map(read, (profile, source, curriculum))
    if not experiment['complete'] or experiment['source_sha256'] != file_hash(curriculum) or (
            experiment['checkpoint_sha256'] != settings['checkpoint_sha256']):
        raise ValueError('Expected the matched PPU training report')
    partitions = prior['partitions']
    earlier = [row for family in partitions['earlier'] for row in family]
    queries = labels(family[:3] for family in FAMILIES)
    supports = [[(reference, pair[0], True), (reference, pair[1], False)] for reference, _, _, pair, _ in FAMILIES]
    validation = [[(reference, pair[0], True), (reference, pair[1], False)] for reference, _, _, _, pair in FAMILIES]
    batches = [*queries, *supports, *validation]
    old = family_texts((*RESERVE, *HOLDOUT))
    old.update(text for name, fold in partitions.items() for rows in ([fold] if name == 'calibration' else fold)
               for left, right, _ in rows for text in (left, right))
    texts = {text for rows in batches for left, right, _ in rows for text in (left, right)}
    if len({normalized(text) for text in texts}) != 9 * len(FAMILIES) or (
            {normalized(text) for text in texts} & {normalized(text) for text in old}):
        raise ValueError('Reserved, training and validation text must stay separate')
    texts.update(text for left, right, _ in earlier for text in (left, right))
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    old_batch = batch(earlier)
    reserve = [row for family in queries for row in family]
    merged = [*earlier, *reserve]
    merged_batch = batch(merged)
    output.mkdir(parents=True, exist_ok=False)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': False, 'promoted': False, 'families': len(FAMILIES), 'retention_cases': len(earlier),
              'updates_per_proposal': 2, 'rates': RATES, 'arms': {}}
    if threshold_only:
        report.pop('rates')
        report.update(threshold_only=True, updates_per_proposal=0)
    for method in ('sequential', 'reptile'):
        name = f'binary_{method}'
        initial = source.with_name(f'{name}.pt')
        if file_hash(initial) != experiment['arms'][name]['weights_sha256']:
            raise ValueError(f'Unexpected archived head for {method}')
        state = torch.load(initial, weights_only=True, map_location='cpu')
        base = nn.Linear(state['state']['weight'].shape[1], 1)
        base.load_state_dict(state['state'], strict=True)
        threshold = state['threshold']
        accepted, candidates, observations = {}, {}, []
        for series, support, check in zip(queries, supports, validation, strict=True):
            reference = series[0][0]
            if threshold_only:
                chosen, proposal = select_threshold(base, batch(support), batch(check), threshold)
                if chosen != threshold:
                    candidates[reference] = chosen
                observations.append({'reference': reference, 'threshold': chosen, 'validation': proposal,
                                     'before': metrics(base, series, batch(series), threshold),
                                     'after': metrics(base, series, batch(series), chosen)})
                continue
            (rate, model), proposal = select(base, batch(support), batch(check), threshold)
            if rate:
                accepted[reference] = model
                candidates[reference] = {'rate': rate, 'state': model.state_dict()}
            observations.append({'reference': reference, 'rate': rate, 'validation': proposal,
                                 'before': metrics(base, series, batch(series), threshold),
                                 'after': metrics(model, series, batch(series), threshold)})
        before = decisions(base, merged_batch, threshold)
        if threshold_only:
            after = torch.tensor([score > candidates.get(reference, threshold)
                                  for (reference, _, _), score in zip(merged, probabilities(base, merged_batch), strict=True)])
        else:
            after = routed(base, accepted, merged, merged_batch, threshold)
        earlier_unchanged = torch.equal(before[:len(earlier)], after[:len(earlier)])
        if not earlier_unchanged or not torch.equal(before[:len(earlier)], decisions(base, old_batch, threshold)):
            raise ValueError(f'Unexpected change in retention with {method}')
        for index, series in enumerate(queries):
            start = len(earlier) + index * len(series)
            model = accepted.get(series[0][0], base)
            cutoff = candidates.get(series[0][0], threshold) if threshold_only else threshold
            if not torch.equal(after[start:start + len(series)], decisions(model, batch(series), cutoff)):
                raise ValueError(f'Unexpected route for {series[0][0]}')
        weights = output / f'{method}.pt'
        torch.save({'base_weights_sha256': file_hash(initial), 'adaptations': candidates}, weights)
        totals = {phase: {metric: sum(case[phase][metric] for case in observations)
                          for metric in ('accepted_equivalents', 'false_equivalences')} for phase in ('before', 'after')}
        report['arms'][method] = {'total': totals, 'accepted': len(candidates), 'earlier_identical': earlier_unchanged,
                                  'observations': observations, 'weights_sha256': file_hash(weights)}
        print(method, totals, 'accepted', len(candidates), flush=True)
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'curriculum', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--threshold-only', action='store_true')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

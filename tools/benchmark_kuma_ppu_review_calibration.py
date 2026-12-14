"""Evaluate service-local calibration from one confirmed equivalent and one changed scope."""

from argparse import ArgumentParser
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import evaluate, normalized
from tools.benchmark_kuma_ppu_description_meta import encode, labels, probabilities
from tools.benchmark_kuma_ppu_pairwise import RESERVE
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


HOLDOUT = (
    ('Aferição de balanças com massas rastreáveis',
     ('Verificar as balanças usando massas com rastreabilidade', 'Aferir as balanças com massas de referência rastreáveis'),
     ('Aferição de balanças com massas sem rastreabilidade', 'Limpeza de balanças com massas rastreáveis'),
     'Efetuar a aferição das balanças com auxílio de massas rastreáveis', 'Aferir as balanças usando apenas a indicação de zero'),
    ('Rotulagem de frascos com mês e ano de preparo',
     ('Rotular os frascos com o ano e o mês em que foram preparados', 'Identificar nos rótulos o mês e o ano de preparo dos frascos'),
     ('Rotulagem de frascos apenas com o ano de preparo', 'Rotulagem de frascos com mês e ano de descarte'),
     'Colocar nos frascos rótulos contendo mês e ano do preparo', 'Identificar os frascos somente pelo lote no rótulo'),
    ('Leitura de umidade no depósito a cada 55 minutos',
     ('Medir a umidade do depósito em intervalos de 55 minutos', 'Fazer leituras de umidade no depósito de 55 em 55 minutos'),
     ('Leitura de umidade no depósito a cada 65 minutos', 'Leitura de umidade nas docas a cada 55 minutos'),
     'Registrar a umidade do depósito a intervalos de 55 minutos', 'Leitura de luminosidade no depósito a cada 55 minutos'),
    ('Exportação de fotografias em PNG com fundo transparente',
     ('Exportar as fotos em PNG preservando a transparência do fundo', 'Gerar arquivos PNG das fotografias com transparência no fundo'),
     ('Exportação de fotografias em PNG com fundo branco', 'Exportação de fotografias em WebP com fundo transparente'),
     'Disponibilizar as imagens fotográficas em PNG sem fundo opaco', 'Exportar fotografias em PNG com fundo opaco'),
    ('Inspeção visual de válvulas antes da reinstalação',
     ('Inspecionar visualmente as válvulas antes de reinstalá-las', 'Examinar as válvulas à vista previamente à reinstalação'),
     ('Inspeção visual de válvulas após a reinstalação', 'Inspeção por ultrassom de válvulas antes da reinstalação'),
     'Fazer o exame visual das válvulas antes que sejam reinstaladas', 'Lubrificar as válvulas antes da reinstalação'),
    ('Limpeza de painéis de vidro sem abrasivos',
     ('Limpar os painéis de vidro sem usar materiais abrasivos', 'Higienizar os painéis de vidro com produtos não abrasivos'),
     ('Limpeza de painéis de vidro com abrasivos', 'Polimento de painéis de vidro sem abrasivos'),
     'Remover a sujeira dos painéis de vidro sem empregar abrasivos', 'Lixar os painéis de vidro para retirar a sujeira'),
)
FRACTIONS = (0., .25, .5, .75, 1.)


def score_families(model, families, batch):
    results = []
    for rows, (reference, _, _, same, change) in zip(labels(family[:3] for family in families), families, strict=True):
        positive, negative = probabilities(model, batch([(reference, same, True), (reference, change, False)]))
        scored = [{'et': left, 'ppu': right, 'equivalent': equivalent, 'score': score}
                  for (left, right, equivalent), score in zip(rows, probabilities(model, batch(rows)), strict=True)]
        results.append({'positive': positive, 'negative': negative, 'rows': scored})
    return results


def assess(families, global_threshold, fraction=None):
    rows = []
    thresholds = []
    for family in families:
        positive, negative = family['positive'], family['negative']
        use_local = fraction is not None and positive > negative
        threshold = negative + fraction * (positive - negative) if use_local else global_threshold
        thresholds.append({'et': family['rows'][0]['et'], 'positive': positive, 'negative': negative,
                           'threshold': threshold, 'used_local': use_local})
        rows.extend({**row, 'accepted': row['score'] > threshold} for row in family['rows'])
    return {**evaluate(rows, [row['accepted'] for row in rows]), 'rows': rows, 'thresholds': thresholds}


def choose_fraction(calibration, global_threshold):
    baseline = assess(calibration, global_threshold)
    candidates = []
    for fraction in FRACTIONS:
        trial = assess(calibration, global_threshold, fraction)
        gained = trial['accepted_equivalents'] > baseline['accepted_equivalents']
        preserves = all(not old['accepted'] or new['accepted']
                        for old, new in zip(baseline['rows'], trial['rows'], strict=True))
        if gained and preserves and trial['false_equivalences'] == 0:
            candidates.append((trial['accepted_equivalents'], fraction))
    return max(candidates)[1] if candidates else None


def family_texts(families):
    return {text for reference, equivalents, changes, positive, negative in families
            for text in (reference, *equivalents, *changes, positive, negative)}


def run(profile, source, curriculum, output):
    settings, previous, prior = map(read, (profile, source, curriculum))
    if (not previous['complete'] or previous['checkpoint_sha256'] != settings['checkpoint_sha256']
            or previous['source_sha256'] != file_hash(curriculum)):
        raise ValueError('Comparison and curriculum must match the active model')
    seen = {normalized(text) for name, partition in prior['partitions'].items()
            for group in ([partition] if name == 'calibration' else partition)
            for left, right, _ in group for text in (left, right)}
    calibration_texts = {normalized(text) for text in family_texts(RESERVE)}
    held_texts = {normalized(text) for text in family_texts(HOLDOUT)}
    if held_texts & (calibration_texts | seen) or len(held_texts) != 7 * len(HOLDOUT):
        raise ValueError('Holdout includes descriptions from a previous experiment')
    earlier = [row for family in prior['partitions']['earlier'] for row in family]
    texts = family_texts((*RESERVE, *HOLDOUT))
    texts.update(text for left, right, _ in earlier for text in (left, right))
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': False, 'promoted': False, 'calibration_families': len(RESERVE),
              'held_families': len(HOLDOUT), 'retention_cases': len(earlier), 'arms': {}}
    for name, metrics in previous['arms'].items():
        weights = source.with_name(f'{name}.pt')
        if file_hash(weights) != metrics['weights_sha256']:
            raise ValueError(f'Saved head changed: {name}')
        state = torch.load(weights, weights_only=True, map_location='cpu')
        model = nn.Linear(state['state']['weight'].shape[1], 1)
        model.load_state_dict(state['state'], strict=True)
        threshold = state['threshold']
        calibration = score_families(model, RESERVE, batch)
        reserve = score_families(model, HOLDOUT, batch)
        fraction = choose_fraction(calibration, threshold)
        global_result = assess(reserve, threshold)
        local_result = assess(reserve, threshold, fraction)
        # Apply the exact-reference lookup to the independent retention battery.
        local_thresholds = {normalized(row['et']): row['threshold'] for row in local_result['thresholds'] if row['used_local']}
        scores = probabilities(model, batch(earlier))
        original = [row['accepted'] for row in metrics['retention_before']['rows']]
        current = [score > local_thresholds.get(normalized(reference), threshold)
                   for (reference, _, _), score in zip(earlier, scores, strict=True)]
        changed = sum(a != b for a, b in zip(original, current, strict=True))
        observed = {'fraction': fraction, 'global': global_result, 'local': local_result,
                    'calibration_global': assess(calibration, threshold),
                    'calibration_local': assess(calibration, threshold, fraction), 'changed_retention_decisions': changed}
        report['arms'][name] = observed
        print(name, fraction, [(row['accepted_equivalents'], row['false_equivalences'])
                              for row in (global_result, local_result)], 'changed retention', changed, flush=True)
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'curriculum', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

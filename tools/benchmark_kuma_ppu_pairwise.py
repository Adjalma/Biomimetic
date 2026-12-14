"""Compare binary and pairwise losses under matched sequential and Reptile schedules."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import normalized
from tools.benchmark_kuma_ppu_description_meta import encode, labels, measure, probabilities, train, update
from tools.train_kuma_ppu_requirement_match import counts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RESERVE = (
    ('Lavagem de filtros com solução neutra sem enxágue',
     ('Lavar os filtros em solução neutra e dispensar o enxágue', 'Lavar os filtros sem enxaguar com solução neutra'),
     ('Lavagem de filtros com solução ácida sem enxágue', 'Lavagem de filtros com solução neutra seguida de enxágue'),
     'Efetuar lavagem dos filtros usando solução neutra sem etapa de enxágue', 'Lavagem de filtros só com água'),
    ('Medição de pressão em cilindros a cada 25 minutos',
     ('Medir a pressão dos cilindros de 25 em 25 minutos', 'Aferir a pressão nos cilindros em intervalos de 25 minutos'),
     ('Medição de pressão em cilindros a cada 35 minutos', 'Medição de temperatura em cilindros a cada 25 minutos'),
     'Verificar a pressão de cada cilindro a intervalos de 25 minutos', 'Medição de pressão em cilindros a cada 50 minutos'),
    ('Entrega de mapas em TIFF sem compactação',
     ('Entregar mapas não compactados no formato TIFF', 'Fornecer os mapas em TIFF sem comprimir os arquivos'),
     ('Entrega de mapas em TIFF compactado', 'Entrega de mapas em JPEG sem compactação'),
     'Disponibilizar arquivos TIFF dos mapas sem aplicar compressão', 'Entregar mapas em TIFF com compressão LZW'),
    ('Separação de etiquetas por unidade de origem',
     ('Separar as etiquetas conforme a unidade de onde vieram', 'Agrupar etiquetas pela unidade remetente'),
     ('Separação de etiquetas por unidade de destino', 'Separação de etiquetas pela data de origem'),
     'Classificar as etiquetas em grupos de acordo com a unidade de origem', 'Separar as etiquetas por mês de impressão'),
    ('Coleta de amostras de tinta antes da mistura',
     ('Colher uma amostra da tinta ainda não misturada', 'Coletar amostras de tinta previamente à mistura'),
     ('Coleta de amostras de tinta depois da mistura', 'Descarte de amostras de tinta antes da mistura'),
     'Retirar amostras de tinta antes que seja feita a mistura', 'Coleta de amostras de tinta durante a mistura'),
    ('Corte de chapas de polímero sem aquecimento',
     ('Cortar as chapas poliméricas a frio', 'Fazer o corte de chapas de polímero sem aplicar calor'),
     ('Corte de chapas de polímero após aquecimento', 'Corte de chapas metálicas sem aquecimento'),
     'Cortar chapas de polímero sem elevar a temperatura', 'Moldagem de chapas de polímero sem aquecimento'),
)


def ranking_update(model, batch, rate):
    features, labels = batch
    scores = model(features).squeeze(-1)
    positive, negative = scores[labels == 1], scores[labels == 0]
    # Retain absolute score calibration while contrasting alternatives from the same ET.
    loss = (F.binary_cross_entropy_with_logits(scores, labels)
            + F.softplus(negative[None, :] - positive[:, None]).mean()) / 2
    gradients = torch.autograd.grad(loss, tuple(model.parameters()))
    with torch.no_grad():
        for parameter, gradient in zip(model.parameters(), gradients, strict=True):
            parameter.sub_(gradient, alpha=rate)


def summary(results):
    metrics = counts(results)
    metrics['ordered_families'] = sum(
        min(row['score'] for row in family['rows'] if row['equivalent'])
        > max(row['score'] for row in family['rows'] if not row['equivalent']) for family in results
    )
    return metrics


def evaluate_adaptation(model, step, rate, threshold, family, examples, earlier, batch):
    candidate = deepcopy(model)
    step(candidate, batch(examples), rate)
    return {
        'before': measure(model, family, batch(family), threshold),
        'after': measure(candidate, family, batch(family), threshold),
        'global_retention': measure(candidate, earlier, batch(earlier), threshold),
    }


def run(profile, previous, output):
    settings, prior = read(profile), read(previous)
    if not prior['complete'] or not prior['expanded'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('The comparison requires the expanded curriculum and matching active checkpoint')
    split = prior['partitions']
    earlier = [row for family in split['earlier'] for row in family]
    held = labels(family[:3] for family in RESERVE)
    support = [[(reference, positive, True), (reference, negative, False)]
               for reference, _, _, positive, negative in RESERVE]
    previous_groups = [*split['training'], split['calibration'], *split['earlier'], *split['reserved'], *split['support']]
    used = {normalized(text) for rows in previous_groups for left, right, _ in rows for text in (left, right)}
    unseen = {normalized(text) for rows in (*held, *support) for left, right, _ in rows for text in (left, right)}
    if used & unseen or len(unseen) != 7 * len(RESERVE):
        raise ValueError('Reserve texts overlap')

    texts = {text for rows in (*split['training'], split['calibration'], earlier, *held, *support)
             for left, right, _ in rows for text in (left, right)}
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {item: question_vector(encoder.model, item) for item in sorted(texts)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    training = [batch(rows) for rows in split['training']]
    calibration = split['calibration']
    calibration_batch = batch(calibration)
    rate = .2
    output.mkdir(parents=True, exist_ok=False)
    report = {
        'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(previous),
        'complete': False, 'promoted': False, 'seed': prior['seed'], 'updates_per_arm': 320,
        'reserve_families': len(held), 'adaptation_rate': rate, 'arms': {},
    }
    for loss_name, step in (('binary', update), ('pairwise', ranking_update)):
        for method, model in train(training, rounds=80, seed=prior['seed'], step=step).items():
            name = f'{loss_name}_{method}'
            threshold = max(score for (_, _, positive), score in zip(calibration, probabilities(model, calibration_batch), strict=True)
                            if not positive)
            base = measure(model, earlier, batch(earlier), threshold)
            candidates = [evaluate_adaptation(model, step, rate, threshold, family, examples, earlier, batch)
                          for family, examples in zip(held, support, strict=True)]
            weights = output / f'{name}.pt'
            torch.save({'state': model.state_dict(), 'threshold': threshold, 'loss': loss_name,
                        'checkpoint_sha256': settings['checkpoint_sha256']}, weights)
            totals = {phase: summary([row[phase] for row in candidates]) for phase in ('before', 'after')}
            old = [{key: row['global_retention'][key] for key in ('accepted_equivalents', 'false_equivalences')}
                   for row in candidates]
            report['arms'][name] = {'weights_sha256': file_hash(weights), 'reserved': totals, 'retention_before': base,
                                    'retention_after': old, 'results': candidates}
            print(name, totals['before'], totals['after'], 'global retention', old, flush=True)
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

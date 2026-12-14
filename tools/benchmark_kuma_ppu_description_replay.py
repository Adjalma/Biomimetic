"""Measure the effect of replay when adapting the ET/PPU description heads."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import encode, measure, probabilities
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


REPLICATION = (
    ('Conversão de filmes em vídeo MP4 sem corte de quadros',
     ('Converter filmes para MP4 preservando todos os quadros', 'Produzir vídeo MP4 a partir dos filmes sem excluir quadros'),
     ('Conversão de filmes em vídeo MKV sem corte de quadros', 'Conversão de filmes em MP4 com corte de quadros',
      'Catalogação de filmes com vídeo MP4 de referência'),
     ('Digitalizar os filmes em MP4 sem cortar quadros', 'Conversão de filmes em vídeo MP4 com redução de quadros')),
    ('Organização de microfichas por data de emissão',
     ('Ordenar microfichas segundo a data em que foram emitidas', 'Classificação das microfichas pela data de emissão'),
     ('Organização de microfichas por assunto', 'Digitalização de microfichas por data de emissão',
      'Organização de fichas de papel por data de emissão'),
     ('Dispor as microfichas em ordem de data de emissão', 'Organização de microfichas por data de recebimento')),
    ('Revisão visual de painéis sem remoção da moldura',
     ('Inspecionar visualmente os painéis sem retirar a moldura', 'Exame visual dos painéis sem remoção da moldura'),
     ('Revisão visual de painéis com remoção da moldura', 'Pintura de painéis sem remoção da moldura',
      'Revisão visual de molduras sem avaliar os painéis'),
     ('Conferência visual dos painéis mantendo a moldura montada', 'Revisar painéis e substituir molduras')),
)
RATIOS = (0.0, 0.25, 0.5, 0.75)
RATE = .2


def update(model, support, replay, ratio):
    candidate = deepcopy(model)
    parameters = tuple(candidate.parameters())

    def loss(batch):
        data, expected = batch
        return F.binary_cross_entropy_with_logits(candidate(data).squeeze(-1), expected)

    value = (1 - ratio) * loss(support)
    if ratio:
        value += ratio * loss(replay)
    gradients = torch.autograd.grad(value, parameters)
    with torch.no_grad():
        for weight, gradient in zip(parameters, gradients, strict=True):
            weight.sub_(gradient, alpha=RATE)
    return candidate


def run(profile, previous, output, *, protect_cached=False):
    settings, prior = read(profile), read(previous)
    if not prior['complete'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected the matching ET/PPU description experiment')
    partitions = prior['partitions']
    train = [row for block in partitions['train'] for row in block]
    known = [row for block in partitions['calibration'] for row in block]
    fresh_rows = [[(left, text, equivalent) for equivalent, group in ((True, positive), (False, negative)) for text in group]
                  for left, positive, negative, _ in REPLICATION]
    fresh_support = [[(left, examples[0], True), (left, examples[1], False)] for left, _, _, examples in REPLICATION]
    sets = partitions['held'] + partitions['support'] + fresh_rows + fresh_support + [train, known]
    texts = sorted({text for rows in sets for left, right, _ in rows for text in (left, right)})
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in texts}
    data = [encode(rows, vectors, True) for rows in sets]
    held, support, fresh, fresh_examples = (data[start:start + 3] for start in (0, 3, 6, 9))
    replay, calibration = data[-2:]
    summary = {'complete': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
               'previous_sha256': file_hash(previous), 'promoted': False, 'arms': {},
               'replay_pairs': len(train), 'ratios': RATIOS, 'adaptation_rate': RATE,
               'protect_cached': protect_cached,
               'replication': {'queries': fresh_rows, 'support': fresh_support}}
    for rule in ('sequential', 'reptile'):
        name = f'structured_{rule}'
        path = previous.with_name(f'{name}.pt')
        if file_hash(path) != prior['arms'][name]['weights_sha256']:
            raise ValueError(f'Previous classifier changed: {name}')
        checkpoint = torch.load(path, weights_only=True, map_location='cpu')
        threshold = checkpoint['threshold']
        before = nn.Linear(replay[0].shape[-1], 1)
        before.load_state_dict(checkpoint['state'], strict=True)
        protected = [(index, label) for index, (_, _, label) in enumerate(known)]
        old = measure(before, known, calibration, threshold)
        prior_false = old['false_equivalences']
        trials = []
        for ratio in RATIOS:
            outcomes = {}
            for phase, rows, queries, examples in (('previous_reserve', partitions['held'], held, support),
                                                  ('replication', fresh_rows, fresh, fresh_examples)):
                measures = []
                for family, batch, additional in zip(rows, queries, examples, strict=True):
                    candidate = update(before, additional, replay, ratio)
                    applied_threshold = threshold
                    reverted = False
                    if protect_cached:
                        observed = probabilities(candidate, calibration)
                        applied_threshold = max(threshold, *(observed[index] for index, label in protected if not label))
                    after = measure(candidate, family, batch, applied_threshold)
                    retained = measure(candidate, known, calibration, applied_threshold)
                    if protect_cached:
                        previous_known = [row['accepted'] for row in old['rows']]
                        adaptation_safe = (retained['false_equivalences'] <= prior_false
                                           and all(not was or now['accepted'] for was, now in zip(previous_known, retained['rows'], strict=True)))
                        if not adaptation_safe:
                            after = measure(before, family, batch, threshold)
                            retained = old
                            applied_threshold = threshold
                            reverted = True
                    if phase == 'previous_reserve' and ratio == 0 and not protect_cached:
                        saved = prior['arms'][name]['held'][len(measures)]
                        expected = [row['accepted'] for row in saved['after']['rows']]
                        if [row['accepted'] for row in after['rows']] != expected:
                            raise ValueError(f'Prior experiment did not replicate for {name}')
                    measures.append({'after': after, 'known_after': retained, 'threshold': applied_threshold,
                                     'reverted': reverted})
                outcomes[phase] = {'accepted': sum(row['after']['accepted_equivalents'] for row in measures),
                                   'wrong': sum(row['after']['false_equivalences'] for row in measures),
                                   'previous_errors': [row['known_after']['false_equivalences'] for row in measures],
                                   'families': measures}
            trials.append({'ratio': ratio, **outcomes})
        summary['arms'][rule] = trials
        print(rule, [(row['ratio'], [(name, row[name]['accepted'], row[name]['wrong'], row[name]['previous_errors'])
                                   for name in ('previous_reserve', 'replication')]) for row in trials], flush=True)
    summary['complete'] = True
    write_report(output, summary)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--protect-cached', action='store_true', help='Raise the threshold to preserve cached controls')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

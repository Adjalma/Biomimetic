"""Evaluate text-only dispatch of description adapters on known and adjacent services."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.research_sources import _words
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import normalized
from tools.benchmark_kuma_ppu_description_constraints import explicit_conflicts
from tools.train_kuma_ppu_requirement_match import NEW_HOLDOUT, NEW_SUPPORT
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


OUTSIDE_CALIBRATION = (
    'Soldagem de suportes em aço', 'Arquivamento de plantas de papel',
    'Conferência de estações a cada 90 minutos', 'Digitalização de gravações por ordem alfabética',
)
OUTSIDE_HELD = (
    'Montagem de suportes em alumínio com soldagem', 'Montagem de suportes em aço sem soldagem',
    'Inspeção de suportes em alumínio sem soldagem',
    'Conversão de plantas em PDF com camadas editáveis', 'Conversão de plantas em SVG com camadas bloqueadas',
    'Criação de plantas em SVG com camadas editáveis',
    'Conferência das estações a cada 15 minutos', 'Limpeza das estações a cada 45 minutos',
    'Conferência dos sensores a cada 45 minutos',
    'Triagem de gravações pela data de emissão', 'Triagem de gravações por assunto',
    'Digitalização de gravações pela data de recebimento',
)


def rank(question, references, vectors, method):
    left = _words(question)
    scores = []
    for label, reference in references.items():
        if method == 'exact':
            score = float(normalized(question) == normalized(reference))
        elif method == 'encoder':
            score = float(vectors[question] @ vectors[reference])
        else:
            right = _words(reference)
            score = len(left & right) / len(left | right)
            if method == 'checked_lexical' and explicit_conflicts(reference, question):
                score = 0.
        scores.append((score, label))
    best, second = sorted(scores, reverse=True)[:2]
    return best[1], best[0], best[0] - second[0]


def measure(records, threshold, margin):
    rows = [{**row, 'route': row['best'] if row['score'] > threshold and row['margin'] >= margin else 'base'}
            for row in records]
    return {'matched': sum(row['route'] == row['expected'] != 'base' for row in rows),
            'incorrect': sum(row['route'] != row['expected'] and row['route'] != 'base' for row in rows),
            'base_correct': sum(row['route'] == row['expected'] == 'base' for row in rows), 'rows': rows}


def run(profile, previous, output):
    settings, prior = read(profile), read(previous)
    if not prior['complete'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('The scoped adaptation report does not match the active model')
    references = {str(i): family[0] for i, family in enumerate(NEW_HOLDOUT, 1)}
    calibration = [(str(i), support[0]) for i, support in enumerate(NEW_SUPPORT, 1)]
    calibration += [('base', q) for q in OUTSIDE_CALIBRATION]
    held = [(str(i), q) for i, family in enumerate(NEW_HOLDOUT, 1) for q in (family[0], *family[1])]
    held += [('base', q) for q in OUTSIDE_HELD]
    if {question for _, question in calibration} & {question for _, question in held}:
        raise ValueError('Routing partitions overlap')
    texts = {q for _, q in calibration + held} | set(references.values())
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}
    report = {'complete': False, 'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'promoted': False, 'references': references, 'arms': {}}
    for method in ('exact', 'encoder', 'lexical', 'checked_lexical'):
        def records(cases):
            rows = []
            for expected, question in cases:
                label, score, margin = rank(question, references, vectors, method)
                rows.append({'question': question, 'expected': expected, 'best': label, 'score': score, 'margin': margin})
            return rows

        cal, reserve = records(calibration), records(held)
        options = []
        for threshold in sorted({0., *(row['score'] for row in cal)}):
            for margin in sorted({0., *(row['margin'] for row in cal)}):
                metrics = measure(cal, threshold, margin)
                if not metrics['incorrect']:
                    options.append((metrics['matched'], margin, threshold))
        _, margin, threshold = max(options)
        if method == 'exact':
            threshold, margin = .5, 1.
        accepted = measure(reserve, threshold, margin)
        report['arms'][method] = {'threshold': threshold, 'margin': margin,
                                  'calibration': measure(cal, threshold, margin), 'held': accepted}
        print(method, {key: value for key, value in accepted.items() if key != 'rows'}, flush=True)
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

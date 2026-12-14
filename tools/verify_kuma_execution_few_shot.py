"""Measure same-family and cross-family few-shot adaptation of archived weights."""

from argparse import ArgumentParser
from itertools import permutations
from pathlib import Path
import re

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_execution_readout_agreement import metrics
from tools.verify_kuma_execution_temporal_reserve import load_weights


SUPPORT = {
    'irrigação': (
        ('Na última rega, quantas mangueiras a equipe usou?', True),
        ('O jardineiro trabalhou ontem. Qual equipamento a ET prevê para a próxima rega?', False),
    ),
    'conferência de lacres': (
        ('A remessa chegou ontem. Em qual embalagem a equipe identificou um lacre rompido?', True),
        ('No último lote houve uma divergência. Quando a próxima conferência deve ser registrada?', False),
    ),
    'restauração de móveis': (
        ('O roteiro prevê tratamento na oficina central. Onde a equipe restaurou as cadeiras de ontem?', True),
        ('A mesa já foi entregue. Em quantos dias o cronograma prevê a restauração da próxima?', False),
    ),
    'inspeção de telhado': (
        ('A rotina exige um laudo. Quais avarias o técnico fotografou durante a inspeção passada?', True),
        ('O técnico emitiu o laudo ontem. Qual documento deve levar à vistoria seguinte?', False),
    ),
}
UPDATES = 4


def adapt(start, features, labels, replay=None, *, replay_weight=.25):
    weight = start.detach().clone().requires_grad_(True)
    for _ in range(UPDATES):
        scores = features @ weight
        binary = F.binary_cross_entropy_with_logits(scores, labels)
        ranking = F.softplus(1 - (scores[0] - scores[1]))
        loss = (binary + ranking) / 2
        if replay is not None:
            replay_features, replay_labels = replay
            loss = ((1 - replay_weight) * loss
                    + replay_weight * F.binary_cross_entropy_with_logits(replay_features @ weight, replay_labels))
        gradient, = torch.autograd.grad(loss, weight)
        with torch.no_grad():
            weight.sub_(2 * gradient)
    return weight.detach()


def run(profile, temporal, challenge, reference, output, *, replication=None, full_matrix=False, replay=False,
        replay_weight=.25):
    if not 0 < replay_weight < 1 or (not replay and replay_weight != .25):
        raise ValueError('A replay weight between zero and one requires replay')
    active, trained, evaluated = map(read, (profile, temporal, reference))
    families = read(challenge)
    if (evaluated['challenge_sha256'] != file_hash(challenge)
            or evaluated['temporal_sha256'] != file_hash(temporal)
            or any(not study['complete'] or study['promoted'] or study['checkpoint_sha256'] != active['checkpoint_sha256']
                   for study in (trained, evaluated)) or set(families) != set(SUPPORT)):
        raise ValueError('Expected the archived contextual challenge and trained classifiers')
    supports = SUPPORT
    used = {row[1] for row in trained['train']}
    used.update(row['question'] for trial in trained['splits'].values() for row in trial['cases'])
    if replication is not None:
        fixture = read(replication)
        used.update(row['question'] for row in evaluated['cases'])
        used.update(question for cases in SUPPORT.values() for question, _ in cases)
        supports, families = fixture['support'], fixture['query']
        if set(supports) != set(families) or set(families).intersection(SUPPORT):
            raise ValueError('Replication needs matching support and query families distinct from the original ones')
        if any([actual for _, actual in examples] != [True, False] for examples in supports.values()):
            raise ValueError('Each support must pair a recorded event with a planned condition')
    queries = [question for cases in families.values() for question, _ in cases]
    support = [question for cases in supports.values() for question, _ in cases]
    if set(support) & (used | set(queries)) or len(set(support)) != len(support):
        raise ValueError('Few-shot supports overlap with previous or reserved examples')
    if replication is not None and (used.intersection(queries) or len(queries) != len(set(queries))):
        raise ValueError('Replication queries overlap with previous examples')
    expected = {row['question']: row for row in evaluated['cases']}
    if replication is None and (len(expected) != len(queries) or set(expected) != set(queries)):
        raise ValueError('Challenge queries diverge from the reference')

    weights = load_weights(temporal, trained)
    patterns = [re.compile(pattern, re.I) for pattern in trained['temporal_cues'].values()]
    encoder = UnifiedKuma.from_profile(profile, active).view('encoder')
    encoded = {}
    replay_rows = [row for index, row in enumerate(trained['train']) if index % 4 < 2] if replay else []
    replay_questions = [question for _, question, _ in replay_rows]
    if set(replay_questions).intersection(queries + support):
        raise ValueError('Replay examples overlap with support or reserved queries')
    with encoder.lock, encoder.model.active(encoder.role), torch.inference_mode():
        for question in queries + support + replay_questions:
            interrogative = ' '.join(part for part in re.split(r'(?<=[.!?])\s+', question)
                                    if part.endswith('?')) or question
            vector = F.normalize(question_vector(encoder.model, interrogative).chunk(2)[0], dim=0).cpu()
            cues = vector.new_tensor([trained['cue_scale'] * bool(p.search(interrogative)) for p in patterns])
            encoded[question] = torch.cat((vector, cues, vector.new_ones(1)))
    replay_batch = None
    if replay_rows:
        replay_batch = (torch.stack([encoded[question] for _, question, _ in replay_rows]),
                        torch.tensor([label for _, _, label in replay_rows], dtype=torch.float32))
    adapted = {}
    for family, cases in supports.items():
        features = torch.stack([encoded[question] for question, _ in cases])
        labels = torch.tensor([label for _, label in cases], dtype=torch.float32)
        adapted[family] = {arm: adapt(weight, features, labels, replay_batch, replay_weight=replay_weight)
                           for arm, weight in weights.items()}

    cases = []
    names = list(families)
    for index, (family, questions) in enumerate(families.items()):
        outside = names[(index + 1) % len(names)]
        for question, actual in questions:
            vector = encoded[question]
            row = {'family': family, 'question': question, 'actual_execution': actual, 'other_support_family': outside}
            for arm, weight in weights.items():
                before = bool(vector @ weight > 0)
                if replication is None and before != expected[question][f'question_only_{arm}']:
                    raise ValueError(f'Frozen prediction differs for {question}')
                row[f'{arm}_before'] = before
                row[f'{arm}_within'] = bool(vector @ adapted[family][arm] > 0)
                row[f'{arm}_cross'] = bool(vector @ adapted[outside][arm] > 0)
                if full_matrix:
                    row[f'{arm}_by_support'] = {origin: bool(vector @ variants[arm] > 0)
                                                 for origin, variants in adapted.items()}
            cases.append(row)
    results = {arm: {stage: metrics(cases, f'{arm}_{stage}') for stage in ('before', 'within', 'cross')}
               for arm in weights}
    report = {'complete': True, 'promoted': False, 'fictional': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'temporal_sha256': file_hash(temporal),
              'challenge_sha256': file_hash(challenge), 'reference_sha256': file_hash(reference),
              'updates_per_family': UPDATES, 'support': supports, 'cases': cases, 'metrics': results,
              'scope': 'Archived query families with fresh two-case supports. Identical local updates for each initialization.'}
    if replication is not None:
        report['replication_sha256'] = file_hash(replication)
        report['scope'] = 'New fictional families, support and queries with identical local updates.'
    if replay_rows:
        report['replay'] = {'loss_weight': replay_weight, 'examples': replay_rows}
    if full_matrix:
        assignments = [dict(zip(names, order, strict=True)) for order in permutations(names)
                       if all(family != origin for family, origin in zip(names, order, strict=True))]
        report['cross_assignments'] = []
        for assignment in assignments:
            assignment_metrics = {}
            for arm in weights:
                predictions = [{**row, 'prediction': row[f'{arm}_by_support'][assignment[row['family']]]}
                               for row in cases]
                assignment_metrics[arm] = metrics(predictions, 'prediction')
            report['cross_assignments'].append({'assignment': assignment, 'metrics': assignment_metrics})
        report['cross_ranges'] = {
            arm: {
                'minimum': min(scores),
                'maximum': max(scores),
                'mean': sum(scores) / len(scores),
                'improved_assignments': sum(score > results[arm]['before']['correct'] for score in scores),
                'regressed_assignments': sum(score < results[arm]['before']['correct'] for score in scores),
            }
            for arm in weights
            for scores in [[entry['metrics'][arm]['correct'] for entry in report['cross_assignments']]]
        }
        print(report['cross_ranges'], flush=True)
    write_report(output, report)
    print(results, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'temporal', 'challenge', 'reference', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--replication', type=Path)
    parser.add_argument('--full-matrix', action='store_true')
    parser.add_argument('--replay', action='store_true')
    parser.add_argument('--replay-weight', type=float, default=.25)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

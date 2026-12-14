"""Measure PPU description retention over successive few-shot updates."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import normalized
from tools.benchmark_kuma_ppu_description_meta import encode, labels, measure, probabilities, update
from tools.benchmark_kuma_ppu_pairwise import RESERVE
from tools.benchmark_kuma_ppu_review_calibration import HOLDOUT, family_texts
from tools.benchmark_kuma_ppu_review_noise import EXTRA_REVIEWS
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def metrics(model, rows, batch, threshold):
    data = measure(model, rows, batch, threshold)
    return {key: value for key, value in data.items() if key != 'rows'}


def trajectory(base, threshold, earlier, tasks, *, replay):
    model = deepcopy(base)
    observed, stages = [], []
    rows, encoded = earlier
    support_history = []
    for queries, query_batch, support in tasks:
        item = queries[0][0]
        before = metrics(model, queries, query_batch, threshold)
        update(model, support, .2)
        rehearsal = support_history[0] if support_history and replay else support
        update(model, rehearsal, .2)
        if replay and support_history:
            support_history.append(support_history.pop(0))
        support_history.append(support)
        observed.append((queries, query_batch))
        new = metrics(model, queries, query_batch, threshold)
        learned = {past[0][0]: metrics(model, past, data, threshold) for past, data in observed}
        stages.append({'item': item, 'before': before, 'after': new, 'seen_families': learned,
                       'retention': metrics(model, rows, encoded, threshold)})
    return model, stages


def guarded_trajectory(base, threshold, earlier, tasks, *, replay):
    model = deepcopy(base)
    rows, encoded = earlier
    protected = [(encoded, decisions(model, encoded, threshold))]
    observed, stages, support_history = [], [], []
    for queries, query_batch, support, validation in tasks:
        before = metrics(model, queries, query_batch, threshold)
        validation_before = decisions(model, validation, threshold)
        expected = validation[1].bool()
        rehearsal = support_history[0] if support_history and replay else support
        chosen = None
        trials = []
        for rate in (.02, .05, .1, .2):
            candidate = deepcopy(model)
            update(candidate, support, rate)
            update(candidate, rehearsal, rate)
            selections = decisions(candidate, validation, threshold)
            correctness = (selections == expected).sum().item()
            exact_retention = all(torch.equal(decisions(candidate, features, threshold), previous)
                                  for features, previous in protected)
            gained = correctness > (validation_before == expected).sum().item()
            false_equivalences = int((selections & ~expected).sum().item())
            trials.append({'rate': rate, 'validation_correct': correctness,
                           'false_equivalences': false_equivalences, 'exact_retention': exact_retention})
            if exact_retention and gained and not false_equivalences:
                if chosen is None or correctness > chosen[0]:
                    chosen = (correctness, rate, candidate)
        if chosen is not None:
            model = chosen[2]
            protected.append((validation, decisions(model, validation, threshold)))
        if replay and support_history:
            support_history.append(support_history.pop(0))
        support_history.append(support)
        observed.append((queries, query_batch))
        learned = {past[0][0]: metrics(model, past, data, threshold) for past, data in observed}
        stages.append({'item': queries[0][0], 'before': before, 'after': metrics(model, queries, query_batch, threshold),
                       'seen_families': learned, 'retention': metrics(model, rows, encoded, threshold),
                       'selected_rate': chosen[1] if chosen is not None else 0., 'trials': trials,
                       'validation_before': (validation_before == expected).sum().item(),
                       'protected_decisions': sum(len(labels) for _, labels in protected)})
    return model, stages


def decisions(model, batch, threshold):
    return torch.tensor(probabilities(model, batch)) > threshold


def run(profile, source, curriculum, output, *, guarded=False):
    settings, experiment, prior = map(read, (profile, source, curriculum))
    if (not experiment['complete'] or experiment['checkpoint_sha256'] != settings['checkpoint_sha256']
            or experiment['source_sha256'] != file_hash(curriculum)):
        raise ValueError('Expected the matched training report for the active model')
    partitions = prior['partitions']
    earlier = [row for family in partitions['earlier'] for row in family]
    held = labels(family[:3] for family in HOLDOUT)
    support = [[(reference, positive, True), (reference, negative, False)]
               for reference, _, _, positive, negative in HOLDOUT]
    old = {normalized(text) for group in (*partitions['training'], partitions['calibration'], earlier)
           for left, right, _ in group for text in (left, right)}
    old |= {normalized(text) for text in family_texts(RESERVE)}
    fresh = {normalized(text) for text in family_texts(HOLDOUT)}
    if fresh & old or len(fresh) != len(HOLDOUT) * 7:
        raise ValueError('Support and evaluation must stay independent of training and prior controls')
    texts = family_texts(HOLDOUT) | {text for left, right, _ in earlier for text in (left, right)}
    if guarded:
        validation_texts = {text for family in EXTRA_REVIEWS for text in family}
        validation_keys = {normalized(text) for text in validation_texts}
        if validation_keys & (fresh | old) or len(validation_keys) != 2 * len(held):
            raise ValueError('Validation examples overlap support, reservation, or retention')
        texts.update(validation_texts)
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    old_batch = batch(earlier)
    tasks = [(family, batch(family), batch(examples)) for family, examples in zip(held, support, strict=True)]
    if guarded:
        tasks = [(*task, batch([(task[0][0][0], positive, True), (task[0][0][0], negative, False)]))
                 for task, (positive, negative) in zip(tasks, EXTRA_REVIEWS, strict=True)]
    output.mkdir(parents=True, exist_ok=False)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': False, 'promoted': False, 'updates_per_stage': 2, 'families': len(tasks),
              'retention_cases': len(earlier), 'adaptation_rate': .2, 'arms': {}}
    if guarded:
        report.update(guarded=True, adaptation_rate=None, candidate_rates=[.02, .05, .1, .2],
                      proposals_per_stage=4, validation_examples_per_family=2)
    adapt = guarded_trajectory if guarded else trajectory
    for method in ('sequential', 'reptile'):
        source_name = f'binary_{method}'
        weights = source.with_name(f'{source_name}.pt')
        if file_hash(weights) != experiment['arms'][source_name]['weights_sha256']:
            raise ValueError(f'Unexpected archived weights for {method}')
        state = torch.load(weights, weights_only=True, map_location='cpu')
        base = nn.Linear(state['state']['weight'].shape[1], 1)
        base.load_state_dict(state['state'], strict=True)
        threshold = state['threshold']
        for replay in (False, True):
            name = f'{method}_{"replay" if replay else "current"}'
            runs = {}
            for order, ordered in (('forward', tasks), ('reverse', list(reversed(tasks)))):
                trained, stages = adapt(base, threshold, (earlier, old_batch), ordered, replay=replay)
                end = stages[-1]
                final = {key: sum(row[key] for row in end['seen_families'].values())
                         for key in ('accepted_equivalents', 'false_equivalences')}
                file = output / f'{name}-{order}.pt'
                torch.save({**state, 'state': trained.state_dict()}, file)
                runs[order] = {'stages': stages, 'final': final, 'final_retention': end['retention'],
                               'weights_sha256': file_hash(file)}
            report['arms'][name] = {'retention_before': metrics(base, earlier, old_batch, threshold), 'runs': runs}
            print(name, {order: (data['final'], data['final_retention']['accepted_equivalents'],
                                 data['final_retention']['false_equivalences']) for order, data in runs.items()}, flush=True)
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'curriculum', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--guarded', action='store_true')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

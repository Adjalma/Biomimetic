"""Compare matched CPU inference costs for compact historical references."""

from argparse import ArgumentParser
from pathlib import Path
from statistics import median
from time import perf_counter

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def evaluate_history(runtime, cases):
    if not cases:
        return {}, {'seconds': 0., 'drafts': 0}
    start = perf_counter()
    result = runtime.write(cases, evaluate, NAMES)
    return result['answers'], {'seconds': perf_counter() - start,
                               'drafts': len(result['base_answers']) + sum(map(len, result['retries'].values()))}


def compare(runtime, cases, normalized, *, first_normalized):
    first, first_metrics = evaluate_history(runtime, normalized if first_normalized else cases)
    alternatives = cases if first_normalized else normalized
    pending = [row for row in alternatives if first[row.key]['answer'] is None]
    retry, retry_metrics = evaluate_history(runtime, pending)
    result = dict(first)
    result.update((key, row) for key, row in retry.items() if row['answer'] is not None)
    exact = {row.key: result[row.key]['answer'] in {render_reply(text, row.values) for text in WORDING[row.group]}
             and result[row.key]['answer'] is not None for row in cases}
    return {'first_correct': sum(row['answer'] is not None for row in first.values()),
            'correct': sum(exact.values()), 'exact': exact, 'answers': result,
            'seconds': first_metrics['seconds'] + retry_metrics['seconds'],
            'drafts': first_metrics['drafts'] + retry_metrics['drafts']}


def run(profile, source, output):
    active, prior = read(profile), read(source)
    if (not prior['complete'] or not prior['compact'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the completed compact history comparison')
    cases = [Case(**row) for row in prior['partitions']['table']]
    normalized = [normalize_historical_case(row) for row in cases]
    runtime = UnifiedKuma.from_profile(profile, active)
    evaluate_history(runtime, cases[:1])
    evaluate_history(runtime, normalized[:1])
    repeated = {'retry_after_compact': [], 'normalized_first': []}
    for order in (tuple(repeated), tuple(reversed(repeated))):
        for name in order:
            trial = compare(runtime, cases, normalized, first_normalized=name == 'normalized_first')
            repeated[name].append(trial)
            print(name, {key: trial[key] for key in ('first_correct', 'correct', 'drafts', 'seconds')}, flush=True)
    summary = {}
    for name, (first, second) in repeated.items():
        if any(first[key] != second[key] for key in ('answers', 'first_correct', 'correct', 'drafts')):
            raise ValueError('Repeated CPU inference produced different outputs')
        summary[name] = {key: first[key] for key in ('first_correct', 'correct', 'drafts', 'answers')}
        summary[name]['seconds'] = [first['seconds'], second['seconds']]
        summary[name]['median_seconds'] = median(summary[name]['seconds'])
    raw, normalized_run = (summary[name] for name in repeated)
    if raw['first_correct'] != prior['normalization']['before'] or raw['correct'] != prior['normalization']['after']:
        raise ValueError('The previously measured recovery did not reproduce')
    changed = sum(row['answer'] != normalized_run['answers'][key]['answer'] for key, row in raw['answers'].items())
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'cases': len(cases), 'device': 'cpu', 'threads': torch.get_num_threads(),
              'changed_wording': changed, 'summary': summary}
    write_report(output, report)
    print('Changed wording', changed, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

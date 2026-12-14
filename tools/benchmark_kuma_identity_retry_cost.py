"""Compare validation-triggered and normalized-first identity drafting in a held batch."""

from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_identity_retry import retry_cases
from tools.benchmark_kuma_identity_writing import validate
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def generate(runtime, rows):
    if not rows:
        return {}, {'seconds': 0., 'cases': 0, 'writer_candidates': 0}
    start = perf_counter()
    result = runtime.write(rows, evaluate, NAMES)
    seconds = perf_counter() - start
    return result['answers'], {'seconds': seconds, 'cases': len(rows),
                               'writer_candidates': len(result['base_answers']) + sum(map(len, result['retries'].values()))}


def acceptable(case, row):
    first, second = (case.values[key].rsplit(' ', 1)[-1] for key in ('A', 'B'))
    return validate(row['answer'], first, second)['accepted']


def benchmark(runtime, cases, *, normalized_first):
    options = {case.key: list(retry_cases(case)) for case in cases}
    primary = {case.key: options[case.key][0] if normalized_first else case for case in cases}
    final, stage = generate(runtime, list(primary.values()))
    stages = [stage]
    selected = {case.key: final[primary[case.key].key] for case in cases}
    original = dict(selected)
    followups = [options[case.key][1:] if normalized_first else options[case.key] for case in cases]
    for offset in range(max(map(len, followups))):
        pending = [(case, variants[offset]) for case, variants in zip(cases, followups, strict=True)
                   if not acceptable(case, selected[case.key])]
        updated, stage = generate(runtime, [retry for _, retry in pending])
        stages.append(stage)
        for case, retry in pending:
            result = updated[retry.key]
            if acceptable(case, result):
                selected[case.key] = result
    rows = {case.key: {'first': original[case.key], 'final': selected[case.key],
                       'first_accepted': acceptable(case, original[case.key]),
                       'final_accepted': acceptable(case, selected[case.key])} for case in cases}
    return {'cases': len(cases), 'first_accepted': sum(row['first_accepted'] for row in rows.values()),
            'final_accepted': sum(row['final_accepted'] for row in rows.values()),
            'seconds': sum(row['seconds'] for row in stages),
            'writer_candidates': sum(row['writer_candidates'] for row in stages), 'stages': stages, 'rows': rows}


def run(profile, previous, output):
    settings, reserve = read(profile), read(previous)
    if not reserve['complete'] or reserve['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected the verified held retry set')
    group = NAMES.index('conflict')
    rows = [Case(row['key'], row['family'], group, row['prompt'], '', row['values']) for row in reserve['cases']]
    runtime = UnifiedKuma.from_profile(profile, settings)
    generate(runtime, [rows[0]])
    results = {}
    for name, normalized_first in (('validation_then_retry', False), ('normalized_first', True)):
        result = benchmark(runtime, rows, normalized_first=normalized_first)
        results[name] = result
        print(name, {key: result[key] for key in ('first_accepted', 'final_accepted', 'writer_candidates', 'seconds')}, flush=True)
    before = results['validation_then_retry']
    if before['first_accepted'] != reserve['before'] or before['final_accepted'] != reserve['after']:
        raise ValueError('The original coverage must reproduce on the same held cases')
    changed = sum(left['final']['answer'] != results['normalized_first']['rows'][key]['final']['answer']
                  for key, left in before['rows'].items())
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'complete': True, 'promoted': False, 'fictional': True, 'device': 'cpu',
              'changed_wording': changed, 'results': results}
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

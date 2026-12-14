"""Select an execution-intent threshold using the archived calibration split."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def measure(cases, method, threshold):
    decisions = [row['predictions']['rules'] or row['logits'][method] > threshold for row in cases]
    return {
        'correct': sum(row['actual_execution'] == decision for row, decision in zip(cases, decisions, strict=True)),
        'missed_execution': sum(row['actual_execution'] and not decision
                                for row, decision in zip(cases, decisions, strict=True)),
        'false_execution': sum(not row['actual_execution'] and decision
                               for row, decision in zip(cases, decisions, strict=True)),
    }


def run(source, output):
    original = read(source)
    if not original['complete'] or original['promoted']:
        raise ValueError('Expected the archived execution-intent experiment')
    splits = original['splits']
    calibration = splits['calibration']['cases']
    report = {'complete': True, 'promoted': False, 'checkpoint_sha256': original['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'threshold_partition': 'calibration',
              'threshold_minimum': 0., 'arms': {}}
    for method in original['weights']:
        thresholds = {0., *(row['logits'][method] for row in calibration if row['logits'][method] > 0)}
        options = [(measure(calibration, method, threshold), threshold) for threshold in thresholds]
        eligible = [(metrics['correct'], threshold) for metrics, threshold in options if not metrics['false_execution']]
        if not eligible:
            raise ValueError('The guarded classifier introduced a calibration false positive')
        _, threshold = max(eligible)
        held = splits['held']['cases']
        diagnostic_threshold = max(row['logits'][method] for row in held if not row['actual_execution'])
        report['arms'][method] = {
            'threshold': threshold,
            'splits': {name: measure(data['cases'], method, threshold) for name, data in splits.items()},
            'diagnostic_range': {
                name: {
                    'highest_planned': max(row['logits'][method] for row in data['cases']
                                           if not row['actual_execution']),
                    'lowest_actual': min(row['logits'][method] for row in data['cases']
                                         if row['actual_execution']),
                }
                for name, data in splits.items()
            },
            'posthoc_zero_false_execution': {
                'threshold': diagnostic_threshold,
                'held': measure(held, method, diagnostic_threshold),
                'public': measure(splits['public']['cases'], method, diagnostic_threshold),
            },
        }
        print(method, report['arms'][method], flush=True)
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    run(**vars(parser.parse_args()))

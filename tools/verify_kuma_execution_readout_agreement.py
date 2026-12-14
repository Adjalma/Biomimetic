"""Measure a fixed agreement gate on archived execution-intent predictions."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def metrics(rows, prediction):
    return {
        'correct': sum(row['actual_execution'] == row[prediction] for row in rows),
        'missed_execution': sum(row['actual_execution'] and not row[prediction] for row in rows),
        'false_execution': sum(not row['actual_execution'] and row[prediction] for row in rows),
    }


def run(source, output):
    study = read(source)
    if not study['complete'] or study['promoted']:
        raise ValueError('Expected the archived readout comparison')
    mean, last = [study['representations'][name] for name in ('mean', 'last')]
    if mean['train'] != last['train'] or mean['updates'] != last['updates'] or mean['objective'] != last['objective']:
        raise ValueError('Readouts used different training data or budgets')
    report = {'complete': True, 'promoted': False, 'checkpoint_sha256': study['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'gate': 'rules OR (mean AND last)', 'splits': {}}
    for split, partition in mean['splits'].items():
        arms = {}
        for method in mean['weights']:
            rows = []
            for first, second in zip(partition['cases'], last['splits'][split]['cases'], strict=True):
                same = ('question', 'family', 'actual_execution')
                if any(first[key] != second[key] for key in same) or (
                        first['predictions']['rules'] != second['predictions']['rules']):
                    raise ValueError('Readout cases or reference predictions differ')
                base = first['predictions']['rules']
                left, right = first['predictions'][method], second['predictions'][method]
                rows.append({**{key: first[key] for key in same}, 'rules': base, 'mean': left, 'last': right,
                             'agreement': base or (left and right)})
            arms[method] = {'cases': rows, 'metrics': {name: metrics(rows, name) for name in (
                'rules', 'mean', 'last', 'agreement')}}
        report['splits'][split] = arms
        print(split, {arm: value['metrics']['agreement'] for arm, value in arms.items()}, flush=True)
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    run(**vars(parser.parse_args()))

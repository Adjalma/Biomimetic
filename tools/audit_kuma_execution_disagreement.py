"""Measure selective classification when paired execution readouts disagree."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def evaluate(trial):
    counts = {'predictions': 0, 'automatic_correct': 0, 'missed_execution': 0,
              'false_execution': 0, 'review_execution': 0, 'review_planned': 0}
    cases = []
    for case in trial['cases']:
        family, actual = case['family'], case['actual_execution']
        decisions = []
        for index, assignment in enumerate(trial['cross_assignments'], 1):
            support = assignment['assignment'][family]
            sequential = case['sequential_by_support'][support]
            reptile = case['reptile_by_support'][support]
            if sequential != reptile:
                decision = 'review_execution' if actual else 'review_planned'
            elif sequential == actual:
                decision = 'automatic_correct'
            else:
                decision = 'missed_execution' if actual else 'false_execution'
            counts['predictions'] += 1
            counts[decision] += 1
            decisions.append({'assignment': index, 'support': support, 'sequential': sequential,
                              'reptile': reptile, 'decision': decision})
        cases.append({'question': case['question'], 'family': family, 'actual_execution': actual, 'decisions': decisions})
    return {'cases': cases, 'counts': counts}


def run(profile, output, trials):
    active = read(profile)
    results = {}
    for path in trials:
        trial = read(path)
        if (not trial['complete'] or not trial['fictional'] or trial['promoted']
                or trial['checkpoint_sha256'] != active['checkpoint_sha256']):
            raise ValueError(f'Unexpected classifier trial: {path.name}')
        results[path.stem] = {'source_sha256': file_hash(path), **evaluate(trial)}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'trials': results})
    for name, metrics in results.items():
        print(name, metrics['counts'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('trials', nargs='+', type=Path)
    run(**vars(parser.parse_args()))

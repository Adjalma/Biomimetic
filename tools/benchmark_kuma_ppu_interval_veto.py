"""Audit frequency constraints independently of the frozen PPU classifier input."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_ppu_description import evaluate
from tools.benchmark_kuma_ppu_intervals import canonical_interval
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FREQUENCY_CUE = re.compile(r'\b(?:a cada|em intervalos? de|frequência)\b', re.I)


def constraint(left, right):
    first, second = canonical_interval(left), canonical_interval(right)
    if first is not None and second is not None:
        return 'same_interval' if first[1] == second[1] else 'different_interval'
    if first is not None or second is not None or FREQUENCY_CUE.search(left) or FREQUENCY_CUE.search(right):
        return 'interval_not_comparable'
    return 'no_interval'


def analyse(rows):
    audited = []
    for row in rows:
        state = constraint(row['et'], row['ppu'])
        accepted = row['baseline']
        audited.append({**row, 'constraint': state, 'numeric_veto': accepted and state != 'different_interval',
                        'require_comparable': accepted and state in ('same_interval', 'no_interval')})
    measures = {}
    for metric in ('baseline', 'numeric_veto', 'require_comparable'):
        values = [row[metric] for row in audited]
        measures[metric] = {**evaluate(audited, values),
                            'changed_decisions': sum(row['baseline'] != current
                                                     for row, current in zip(audited, values, strict=True))}
    return {**measures, 'rows': audited}


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the interval classifier report for the active model')
    arms = {name: {partition: analyse(data['rows']) for partition, data in trial.items()}
            for name, trial in prior['arms'].items()}
    for name, trial in arms.items():
        print(name, {part: {mode: (stats['accepted_equivalents'], stats['false_equivalences'], stats['changed_decisions'])
                           for mode, stats in results.items() if mode != 'rows'} for part, results in trial.items()}, flush=True)
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'families': prior['families'], 'arms': arms}
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

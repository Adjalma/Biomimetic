"""Test a verified normalized evidence view for historical references."""

import argparse
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import compare, read


HISTORIC = NAMES.index('historic')


def run(model, fixtures, output):
    runtime = UnifiedKuma(model)
    source = read(fixtures)
    report = {'checkpoint_sha256': file_hash(model), 'checks': {}}
    for split in ('calibration', 'held'):
        rows = [Case(**row) for row in source[split]]
        base = runtime.write(rows, evaluate, NAMES)['answers']
        pending = [row for row in rows if row.group == HISTORIC and base[row.key]['answer'] is None]
        retry = runtime.evaluate_writer([normalize_historical_case(row) for row in pending], evaluate)
        after = base | {key: row for key, row in retry.items() if row['answer'] is not None}
        if any(after[key] != old for key, old in base.items() if old['answer'] is not None):
            raise ValueError('An accepted answer changed')
        report['checks'][split] = {'baseline': base, 'retry': retry, 'final': after,
                                   'comparison': compare(base, after, rows),
                                   'history': compare(base, after, [row for row in rows if row.group == HISTORIC])}
        write_report(output, report)
        history = report['checks'][split]['history']
        print(split, history['archived_correct'], '->', history['correct'], '/', history['cases'], flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('model', 'fixtures', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    run(args.model, args.fixtures, args.output)


if __name__ == '__main__':
    main()

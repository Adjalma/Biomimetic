"""Check a fixed agreement rule on archived public and fictional evaluations."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_execution_readout_agreement import metrics


def run(output, sources):
    report = {'complete': True, 'promoted': False, 'gate': 'rules OR (mean AND question_only)', 'studies': {}}
    for path in sources:
        archive = read(path)
        if not archive['complete'] or archive['promoted']:
            raise ValueError(f'Expected a completed research evaluation: {path}')
        sha = report.setdefault('checkpoint_sha256', archive['checkpoint_sha256'])
        if archive['checkpoint_sha256'] != sha:
            raise ValueError('The source evaluations used different checkpoints')
        cases = []
        for original in archive['cases']:
            row = {key: original[key] for key in ('family', 'question', 'actual_execution', 'rules')}
            for method in ('sequential', 'reptile'):
                row[method] = original['rules'] or (
                    original[f'mean_{method}'] and original[f'question_only_{method}']
                )
            cases.append(row)
        comparisons = {arm: metrics(cases, arm) for arm in ('rules', 'sequential', 'reptile')}
        report['studies'][path.name] = {
            'source_sha256': file_hash(path), 'fictional': archive['fictional'],
            'cases': cases, 'metrics': comparisons,
        }
        print(path.name, comparisons, flush=True)
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('sources', type=Path, nargs='+')
    run(**vars(parser.parse_args()))

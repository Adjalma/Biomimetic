"""Replay the archived GPU splits with and without the installed writer projection."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.merge_kuma_learned_band import assess
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import compare, read


def run(profile, kaggle_runs, output, *, promotion_path=None, gpu_report=None):
    active = read(profile)
    if promotion_path is None:
        promotion_path = Path(active['learned_band_report'])
    promotion = read(promotion_path)
    lineage = read(promotion_path.with_name('projecao-kaggle-verificada.json'))
    installed = lineage['installed_projection']
    method = installed['method']
    round_record = read(kaggle_runs)['second_round']
    if gpu_report is None:
        gpu_report = Path(round_record['local_report'])
    if (not lineage['complete'] or not promotion['retention_gate']
            or lineage['checkpoint_sha256'] != active['checkpoint_sha256']
            or promotion['artifact']['sha256'] != active['checkpoint_sha256']
            or active.get('latest_kaggle_version', installed['kaggle_version']) != installed['kaggle_version']
            or round_record['version'] != installed['kaggle_version']
            or file_hash(gpu_report) != installed['report_sha256']
            or promotion['gpu_report_sha256'] != installed['report_sha256']
            or method != promotion['winner'] or not installed['matches_active'][method]):
        raise ValueError('Active checkpoint and archived GPU evidence disagree')

    fixtures_path = gpu_report.with_name('cases.json')
    fixtures = read(fixtures_path)
    splits = {split: [Case(**row) for row in fixtures[split]]
              for split in ('protected', 'calibration', 'held')}
    rows = [row for group in splits.values() for row in group]
    baseline = promotion['reference']
    promoted = promotion['arms'][method]['output']
    training = [row for split in ('train', 'replay') for row in fixtures[split]]
    keys = {row.key for row in rows}
    if (keys != baseline.keys() or keys != promoted.keys() or len(keys) != len(rows)
            or keys.intersection(row['key'] for row in training)
            or {row.prompt for row in rows}.intersection(row['prompt'] for row in training)
            or {row.family for row in splits['held']}.intersection(row['family'] for row in fixtures['train'])):
        raise ValueError('Evaluation splits overlap with training or differ from the archived comparison')

    runtime = UnifiedKuma.from_profile(profile, active)
    learned = runtime.metadata['learned_band']
    if (learned['method'] != method or learned['source_report'] != installed['report_sha256']
            or learned['weights_sha256'] != installed['archived_weights'][method]['sha256']):
        raise ValueError('Active projection metadata does not match its archived evidence')
    band = learned['role']
    routes = {state: (bands,) if isinstance(bands, str) else tuple(bands)
              for state, bands in runtime.metadata['writer_retry_routes'].items()}
    enabled_states = {state for state, choices in routes.items() if band in choices}
    if (not enabled_states or band not in runtime.model.bands
            or any(routes[state].count(band) != 1 or routes[state][-1] != band for state in enabled_states)):
        raise ValueError('The installed projection must be the final retry for its enabled states')
    without = {state: tuple(choice for choice in choices if choice != band)
               for state, choices in routes.items()}
    print(f'Replaying {len(rows)} cases with the {band} retry disabled', flush=True)
    before = runtime.write(rows, evaluate, NAMES, routes=without)['answers']
    print('Replaying pending cases with the installed retry', flush=True)
    after = dict(before)
    for state in routes:
        if state not in enabled_states:
            continue
        pending = [row for row in rows if NAMES[row.group] == state and before[row.key]['answer'] is None]
        retries = runtime.evaluate_writer(pending, evaluate, band=band) if pending else {}
        after.update((key, result) for key, result in retries.items() if result['answer'] is not None)

    results = {split: assess(before, after, cases) for split, cases in splits.items()}
    archive_differences = {'projection_disabled': compare(baseline, before, rows)['changes'],
                           'projection_enabled': compare(promoted, after, rows)['changes']}
    valid = (not any(archive_differences.values()) and not results['protected']['changes']
             and not any(result['regressions'] for result in results.values())
             and results['held']['correct'] > results['held']['archived_correct'])
    report = {'complete': valid, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'kaggle_version': installed['kaggle_version'], 'method': method, 'band': band,
              'fixtures_sha256': file_hash(fixtures_path), 'promotion_report_sha256': file_hash(promotion_path),
              'scope': 'Archived writer cases on CPU. The installed retry is withheld only in memory.',
              'archive_differences': archive_differences, 'splits': results}
    write_report(output, report)
    for split, result in results.items():
        print(f"{split}: {result['archived_correct']} -> {result['correct']}/{result['cases']}", flush=True)
    if not valid:
        raise ValueError(f'The replay differed from the archived results: {output}')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('kaggle_runs', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--promotion-report', dest='promotion_path', type=Path)
    parser.add_argument('--gpu-report', type=Path)
    parser.add_argument('--threads', type=int, default=3)
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    run(args.profile, args.kaggle_runs, args.output, promotion_path=args.promotion_path, gpu_report=args.gpu_report)


if __name__ == '__main__':
    main()

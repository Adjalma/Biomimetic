"""Re-evaluate competing-evidence conflict drafts by ranking complete formulations."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.train_gps_workflow_writer import Case, NAMES, WORDING
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_projection_complete_responses import rank


def run(profile, competing_path, kaggle_path, output):
    active, competing, kaggle = map(read, (profile, competing_path, kaggle_path))
    if (not competing['complete'] or not competing['fictional'] or competing['promoted']
            or competing['checkpoint_sha256'] != active['checkpoint_sha256']
            or competing['source_sha256'] != file_hash(kaggle_path)):
        raise ValueError('Expected the archived competing-evidence transfer trial')
    group = NAMES.index('conflict')
    runtime = UnifiedKuma.from_profile(profile, active)
    start, end, columns = add_candidate(runtime, kaggle['band'][1] - kaggle['band'][0])
    if [start, end] != kaggle['band']:
        raise ValueError('The transfer projection is unavailable in this runtime')
    rows = []
    for method, stats in kaggle['arms'].items():
        weight_file = kaggle_path.with_name(f'{method}.pt')
        digest = stats['weights_sha256']
        if digest != competing['weights'][method] or digest != file_hash(weight_file):
            raise ValueError(f'Unexpected transfer projection: {method}')
        weight = torch.load(weight_file, map_location='cpu', weights_only=True)
        if weight.shape != columns.shape or not torch.isfinite(weight).all():
            raise ValueError(f'Invalid transfer projection: {method}')
        archived = [row for row in competing['results']['competing'][f'{method}_direct']['cases']
                    if row['case']['group'] == group]
        cases = [Case(**row['case']) for row in archived]
        with torch.no_grad():
            columns.copy_(weight)
        try:
            ranked = runtime.evaluate_writer(cases, rank, band='gps_transfer')
        finally:
            with torch.no_grad():
                columns.zero_()
        for source, case in zip(archived, cases, strict=True):
            draft = source['output']['draft']
            compatible = exact_reply_prefix(WORDING[group])
            mismatch = next((i for i in range(1, len(draft) + 1) if not compatible(draft[:i])), None)
            options = ranked[case.key]
            candidates = {'ranking': options[0]['answer'], 'fixed': render_reply(WORDING[group][0], case.values)}
            candidate_checks = {name: bool(value) and not any(noise in value for noise in source['distractors'])
                                and all(evidence in value for evidence in case.values.values()) for name, value in candidates.items()}
            rows.append({'method': method, 'key': case.key, 'values': case.values, 'distractors': source['distractors'],
                         'archived': source['output'], 'archive_pass': source['pass'], 'first_incompatible_character': mismatch,
                         'draft_utf8_bytes': len(draft.encode()), 'ranked': options, 'answers': candidates, 'passes': candidate_checks})
    if torch.count_nonzero(columns):
        raise ValueError('Experimental weights remained in memory')
    totals = {method: {'cases': sum(row['method'] == method for row in rows), **{
        key: sum(row['passes'][key] for row in rows if row['method'] == method) for key in ('ranking', 'fixed')},
        'archived': sum(row['archive_pass'] for row in rows if row['method'] == method)} for method in kaggle['arms']}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
                          'source_sha256': file_hash(competing_path), 'kaggle_sha256': file_hash(kaggle_path),
                          'weights': competing['weights'], 'totals': totals, 'cases': rows})
    print(totals, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'competing_path', 'kaggle_path', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

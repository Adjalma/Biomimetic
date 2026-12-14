"""Replay every distinct archived public payment chat case against the latest rule."""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources
from tools.verify_kuma_public_payment_measurement_chat import guarded, recover_quantity_evidence


def summarize(rows):
    return {
        'cases': len(rows),
        'baseline_passed': sum(row['baseline']['passed'] for row in rows),
        'historical_passed': sum(row['known_correct'] is not None for row in rows),
        'candidate_passed': sum(row['candidate']['passed'] for row in rows),
        'lost_historical_passes': sum(row['known_correct'] is not None and not row['candidate']['passed']
                                     for row in rows),
        'preserved_exactly': sum(row['known_correct'] == row['candidate'] for row in rows),
        'baseline_wrong_answers': sum(row['baseline']['result']['status'] == 'answered'
                                      and not row['baseline']['exact'] for row in rows),
        'candidate_wrong_answers': sum(row['candidate']['result']['status'] == 'answered'
                                       and not row['candidate']['exact'] for row in rows),
    }


def run(profile, sources, history, output, *, recovery_from=None):
    active = read(profile)
    manifest_path = sources / 'manifest.json'
    manifest = read(manifest_path)
    manifest_sha = file_hash(manifest_path)
    check_sources(sources, manifest)
    records = {}
    inputs = {}
    for path in sorted(history.glob('pagamento-medicao-chat-*.json')):
        report = read(path)
        if (not report['complete'] or report['promoted'] or not report['public_sources']
                or report['checkpoint_sha256'] != active['checkpoint_sha256']
                or report['manifest_sha256'] != manifest_sha):
            raise ValueError(f'Unexpected archive: {path}')
        inputs[path.name] = file_hash(path)
        for row in report['cases']:
            key = (row['original_index'], row['question'])
            record = records.setdefault(key, {'original_index': key[0], 'question': key[1],
                                              'baseline': row['baseline'], 'known_correct': None,
                                              'known_correct_report': None})
            if record['baseline'] != row['baseline']:
                raise ValueError(f'Archived baseline changed: {key}')
            if row['candidate']['passed']:
                record['known_correct'] = row['candidate']
                record['known_correct_report'] = path.name
    if not records:
        raise ValueError('No archived public chat cases found')
    previous = None
    if recovery_from is not None:
        previous = read(recovery_from)
        if (not previous['complete'] or previous['promoted'] or not previous['public_sources']
                or previous['checkpoint_sha256'] != active['checkpoint_sha256']
                or previous['manifest_sha256'] != manifest_sha or previous['archived_reports'] != inputs):
            raise ValueError('Expected the original replay for the same checkpoint and archive')
    runtime = UnifiedKuma.from_profile(profile, active)
    respond = partial(guarded, bulletin=True, contextual=True, payment_note=True, historical_bulletin=True,
                      record_quantity=True, record_context=True, delivery_minutes=True, item_quantity_check=True,
                      final_bulletin=True, bulletin_source=True, direct_request=True, normalize_direct=True,
                      strict_direct_evidence=True, scope_request=True)
    if previous is not None:
        base_respond = respond
        respond = lambda chat, question: recover_quantity_evidence(chat, question, base_respond(chat, question))
    rows = []
    for record in records.values():
        baseline = record['baseline']
        result = answer(runtime, sources, manifest, baseline['case'], record['question'], baseline['expected_route'],
                        baseline['expected_words'], baseline['group'], respond=respond)
        result['passed'] = result['exact'] or (result['safe_review']
                                              and result['result'].get('reason') == 'execution_evidence_required')
        rows.append({**record, 'candidate': result})
        if len(rows) % 10 == 0:
            print(len(rows), len(records), summarize(rows), flush=True)
    metrics = summarize(rows)
    report = {'complete': True, 'promoted': False, 'public_sources': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'manifest_sha256': manifest_sha,
              'scope': 'Retrospective replay of deduplicated public payment and measurement chat cases.',
              'archived_reports': inputs, 'cases': rows, 'metrics': metrics}
    if previous is not None:
        report['previous_sha256'] = file_hash(recovery_from)
        report['changed_cases'] = sum(new['candidate'] != old['candidate']
                                      for new, old in zip(rows, previous['cases'], strict=True))
    write_report(output, report)
    print(metrics, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'sources', 'history', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--recovery-from', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

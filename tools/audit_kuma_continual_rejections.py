"""Attribute each archived continual-learning proposal to its actual rejection criteria."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path


def audit(source):
    data = json.loads(source.read_bytes())
    if not data['complete'] or not data['guarded'] or data['promoted']:
        raise ValueError('Expected the original guarded continual-learning experiment')
    rows = []
    arms = {}
    for name, arm in data['arms'].items():
        for order, run in arm['runs'].items():
            for stage in run['stages']:
                if len(stage['trials']) != data['proposals_per_stage']:
                    raise ValueError('Incomplete set of learning-rate proposals')
                eligible = False
                for trial in stage['trials']:
                    gain = trial['validation_correct'] - stage['validation_before']
                    failed = ([] if gain > 0 else ['no_validation_gain']) + (
                        [] if trial['exact_retention'] else ['changed_protected_decision']) + (
                        ['accepted_scope_change'] if trial['false_equivalences'] else [])
                    eligible = eligible or not failed
                    rows.append({'arm': name, 'order': order, 'family': stage['item'], 'rate': trial['rate'],
                                 'gain': gain, 'validation_before': stage['validation_before'],
                                 'validation_after': trial['validation_correct'], 'exact_retention': trial['exact_retention'],
                                 'false_equivalences': trial['false_equivalences'], 'failed': failed})
                if eligible != bool(stage['selected_rate']):
                    raise ValueError('Promotion did not match the archived criteria')
        subset = [row for row in rows if row['arm'] == name]
        arms[name] = {'proposals': len(subset), 'gained': sum(row['gain'] > 0 for row in subset),
                      'preserved': sum(row['exact_retention'] for row in subset),
                      'accepted': sum(not row['failed'] for row in subset)}
    reasons = Counter(reason for row in rows for reason in row['failed'])
    patterns = Counter('+'.join(row['failed']) or 'accepted' for row in rows)
    gains = [row for row in rows if row['gain'] > 0]
    with source.open('rb') as stream:
        digest = file_digest(stream, 'sha256').hexdigest()
    return {'complete': True, 'promoted': False, 'retrospective': True, 'source_sha256': digest,
            'checkpoint_sha256': data['checkpoint_sha256'], 'proposals': len(rows), 'reasons': dict(reasons),
            'patterns': dict(patterns), 'arms': arms, 'gains': gains, 'cases': rows}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    report = audit(args.source)
    temp = args.output.with_suffix('.tmp')
    temp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temp.replace(args.output)
    print({key: report[key] for key in ('proposals', 'reasons', 'patterns', 'arms')})

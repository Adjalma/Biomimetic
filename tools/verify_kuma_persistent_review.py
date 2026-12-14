"""Verify revision-bound review persistence across independent Python processes."""

from argparse import ArgumentParser
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_revision_bound_review import comparison_cases, decision, recall, scope


def revision_key(fields):
    return json.dumps(fields, ensure_ascii=False, separators=(',', ':'))


def store(connection, result, review):
    note = decision(result, review)
    cursor = connection.execute(
        'INSERT INTO reviews (revision, label) VALUES (?, ?) ON CONFLICT DO NOTHING',
        (revision_key(note['scope']), note['human_review']),
    )
    return cursor.rowcount == 1


def retrieve(connection, result):
    if 'documents' not in result or 'item' not in result:
        return result
    fields = scope(result)
    rows = connection.execute('SELECT label FROM reviews WHERE revision = ?', (revision_key(fields),))
    return recall(result, [{'scope': fields, 'human_review': label} for (label,) in rows])


def worker(database):
    instructions = json.load(sys.stdin)
    results = []
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('''
            CREATE TABLE IF NOT EXISTS reviews (
                revision TEXT NOT NULL,
                label TEXT NOT NULL CHECK (label IN ('equivalent_text', 'different_service')),
                PRIMARY KEY (revision, label)
            )
        ''')
        for action, result, label in instructions:
            if action == 'read':
                results.append(retrieve(connection, result))
            elif action == 'write':
                try:
                    results.append({'inserted': store(connection, result, label)})
                except ValueError as error:
                    results.append({'error': str(error)})
            else:
                raise ValueError(f'Unknown operation {action}')
    json.dump(results, sys.stdout, ensure_ascii=False)


def invoke(database, *instructions):
    process = subprocess.run(
        [sys.executable, '-m', __spec__.name, '--worker', str(database)],
        input=json.dumps(instructions, ensure_ascii=False), text=True,
        stdout=subprocess.PIPE, check=True, timeout=60,
    )
    return json.loads(process.stdout)


def run(profile, output):
    settings = read(profile)
    original, cases = comparison_cases()
    with TemporaryDirectory() as directory:
        database = Path(directory) / 'reviews.sqlite3'
        saved, = invoke(database, ('write', original, 'equivalent_text'))
        restored, *isolated = invoke(database, ('read', original, None),
                                     *(('read', result, None) for result in cases.values()))
        duplicate, conflict, invalid, stale = invoke(
            database, ('write', original, 'equivalent_text'), ('write', original, 'different_service'),
            ('write', original, 'approve'), ('write', cases['stale_et'], 'equivalent_text'),
        )
        unresolved, = invoke(database, ('read', original, None))
        with closing(sqlite3.connect(database)) as connection:
            row_count, = connection.execute('SELECT COUNT(*) FROM reviews').fetchone()
    checks = {
        'initial_write': saved == {'inserted': True},
        'restored_after_exit': restored == {**original, 'description_review': 'equivalent_text'},
        **{f'isolated_{name}': actual == expected
           for (name, expected), actual in zip(cases.items(), isolated, strict=True)},
        'duplicate_is_idempotent': duplicate == {'inserted': False} and row_count == 2,
        'conflict_visible_after_exit': conflict == {'inserted': True}
        and unresolved == {**original, 'description_review': 'conflicting_reviews'},
        'label_must_be_explicit': invalid == {'error': 'Explicit human review required'},
        'stale_comparison_cannot_be_reviewed': stale == {'error': 'The selected item has no description review'},
    }
    report = {
        'checkpoint_sha256': settings['checkpoint_sha256'], 'complete': all(checks.values()),
        'passed': sum(checks.values()), 'promoted': False, 'checks': checks,
        'workers': 4, 'persisted_decisions': row_count,
        'scope': 'Research-only SQLite memory over fictional ET/PPU comparison results.',
    }
    write_report(output, report)
    print(f"Persistent reviews: {report['passed']}/{len(checks)}", flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', nargs='?', type=Path)
    parser.add_argument('output', nargs='?', type=Path)
    parser.add_argument('--worker', type=Path)
    args = parser.parse_args()
    if args.worker is not None:
        worker(args.worker)
    elif args.profile is None or args.output is None:
        parser.error('profile and output are required')
    elif not run(args.profile, args.output):
        raise SystemExit(1)

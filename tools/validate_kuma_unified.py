"""Replay the archived release checks against the unified research entry points."""

import argparse
import json
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256, read_gps_export
from kuma_native.gps_pilot import GpsPilot
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_procedure_staircase import write_report


def read(path):
    return json.loads(path.read_bytes())


def compare(expected, measured, rows):
    changes = {row.key: {'expected': expected[row.key], 'measured': measured[row.key]}
               for row in rows if expected[row.key]['answer'] != measured[row.key]['answer']}
    return {'cases': len(rows), 'archived_correct': sum(expected[row.key]['answer'] is not None for row in rows),
            'correct': sum(measured[row.key]['answer'] is not None for row in rows), 'changes': changes}


def conversation(runtime, previous):
    path = previous / 'gps-et-13-secoes/et-aprovada-ficticia.json'
    export = read_gps_export(path)
    reference = read(previous / 'reproducao-demo-gps.json')
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route
    pilot = GpsPilot(chat, lambda _: (export, str(path)))

    def evidence_by_revision(record):
        return {key: {**field, 'source': Path(field['source']).name} for key, field in record.items()}

    outcomes = {}
    for name, row in reference.items():
        if not isinstance(row, dict) or 'question' not in row:
            continue
        actual = pilot.answer(export['id'], export['updated_at'], row['question'],
                              expected_document_sha256=gps_document_sha256(export))
        fields = ('status', 'answer', 'route', 'reason', 'mode', 'redrafted', 'clause_correction', 'evidence')
        expected = {key: row.get(key) for key in fields}
        measured = {key: actual.get(key) for key in fields}
        for record in (expected, measured):
            if record['evidence'] is not None:
                record['evidence'] = evidence_by_revision(record['evidence'])
        outcomes[name] = {'same': expected == measured, 'expected': expected, 'measured': measured}
    if len(outcomes) < 5:
        raise ValueError('The conversation archive is incomplete')
    return outcomes


def run(checkpoint, previous, output, *, device='cpu'):
    report = {'checkpoint': str(checkpoint), 'sha256': file_hash(checkpoint), 'checks': {}}
    checks = report['checks']
    runtime = UnifiedKuma(checkpoint, device=device)
    checks['conversation'] = conversation(runtime, previous)
    write_report(output, report)
    print('Conversation', {k: v['same'] for k, v in checks['conversation'].items()}, flush=True)
    if runtime.quantity_writers:
        from tools.benchmark_quantity_branching import measure
        from tools.train_quantity_language_diversity import Case as QuantityCase

        quantity = previous / 'quantidades-transferencia-nova'
        reserve = [QuantityCase(**{key: value for key, value in row.items() if key != 'form'})
                   for row in read(quantity / 'cases.json')]
        expected = read(quantity / 'verificacao-execucao.json')
        measured = runtime.write_quantities(reserve, measure)
        checks['quantities'] = {'same': measured == {key: expected[key] for key in measured},
                                'correct': sum(row['accepted'] is not None for row in measured['final'].values()),
                                'cases': len(reserve)}
        write_report(output, report)
        print('Quantities', checks['quantities'], flush=True)
    sources = {
        'incorporated': ('correcao', 'reserved', 'incorporated'),
        'conflict': ('conflitos', 'reserved', 'conflict'),
        'interview': ('entrevistas', 'new_conflicts', 'conflict'),
    }
    for name, (directory, partition, group) in sources.items():
        source = previous / f'kuma-500m-{directory}'
        fixture = read(source / 'cases.json')
        archive = read(source / 'report.json')
        target = [Case(**row) for row in fixture[partition] if NAMES[row['group']] == group]
        protected = [Case(**row) for row in fixture.get('protected', [])] if name == 'incorporated' else []
        rows = protected + target
        received = runtime.write(rows, evaluate, NAMES)
        sequence = archive['arms']['sequential']
        expectations = (sequence.get('routed_answers') or sequence.get('answers') or sequence['final'])
        checks[name] = {'baseline': compare(archive['reference'], received['base_answers'], rows)
                        if name == 'incorporated' else None,
                        'protected': compare(archive['reference'], received['answers'], protected),
                        'corrected': compare(expectations, received['answers'], target)}
        write_report(output, report)
        print(name, {key: (value['correct'], value['cases'], len(value['changes']))
                     for key, value in checks[name].items() if value is not None}, flush=True)
    report['retention_gate'] = (
        all(row['same'] for row in checks['conversation'].values())
        and all(not checks[name][key]['changes'] for name in sources for key in ('protected', 'corrected'))
        and not checks['incorporated']['baseline']['changes']
        and checks.get('quantities', {'same': True})['same']
    )
    write_report(output, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('checkpoint', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--threads', type=int, default=3)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    if not run(args.checkpoint, args.previous, args.output, device=args.device)['retention_gate']:
        raise SystemExit('Retention gate failed')


if __name__ == '__main__':
    main()

"""Compare Kuma's existing execution detector with the experimental question focus."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.long_training import file_hash
from tools.audit_kuma_delivery_filter_components import focused_signal
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(source, public, output, *, clarification_report=None):
    focus, archive = map(read, (source, public))
    if (not focus['complete'] or focus['promoted'] or not focus['fictional'] or not archive['complete']
            or focus['checkpoint_sha256'] != archive['checkpoint_sha256']):
        raise ValueError('Expected the archived focus experiment and public benchmark')
    groups = {}
    fixtures = {name: group['cases'] for name, group in focus['groups'].items()}
    fixtures['public_original'] = [{'question': row['question'], 'actual': row['group'] == 'actual_execution'}
                                   for row in archive['cases']]
    for name, cases in fixtures.items():
        rows = []
        for case in cases:
            question = case['question']
            span, focused = focused_signal(question)
            if 'focused' in case and (span, focused) != (case['focus'], case['focused']):
                raise ValueError('The archived question focus changed')
            native = asks_execution_status(question)
            native_focused = asks_execution_status(span)
            rows.append({'question': question, 'actual': case['actual'], 'focus': span, 'native': native,
                         'focused': focused, 'native_focused': native_focused,
                         'combined': native_focused or focused})
        metrics = {method: {'detected': sum(row[method] and row['actual'] for row in rows),
                            'false_alerts': sum(row[method] and not row['actual'] for row in rows)}
                   for method in ('native', 'focused', 'native_focused', 'combined')}
        groups[name] = {'actual_cases': sum(row['actual'] for row in rows), 'total': len(rows),
                        'metrics': metrics, 'cases': rows}
        print(name, metrics, flush=True)
    write_report(output, {'complete': True, 'promoted': False, 'retrospective': True,
                          'checkpoint_sha256': focus['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'public_sha256': file_hash(public), 'groups': groups})
    if clarification_report is not None:
        evaluation = {}
        for name, group in groups.items():
            rows = []
            for row in group['cases']:
                decision = 'execution_record' if row['native'] else 'clarify' if row['focused'] else 'contract_lookup'
                rows.append({'question': row['question'], 'actual': row['actual'], 'decision': decision,
                             'clarification': 'Você quer saber o que o contrato prevê ou o que aconteceu de fato?'
                             if decision == 'clarify' else None})
            outcomes = {key: {label: sum(row['decision'] == key and row['actual'] == expected for row in rows)
                              for label, expected in (('actual', True), ('planned', False))}
                        for key in ('execution_record', 'clarify', 'contract_lookup')}
            evaluation[name] = {'outcomes': outcomes, 'cases': rows}
            print(name, outcomes, flush=True)
        write_report(clarification_report, {'complete': True, 'promoted': False, 'retrospective': True,
                                             'checkpoint_sha256': focus['checkpoint_sha256'],
                                             'source_sha256': file_hash(output), 'groups': evaluation})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'public', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--clarification-report', type=Path)
    run(**vars(parser.parse_args()))

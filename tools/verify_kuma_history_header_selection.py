"""Check historical selection under reordered and ambiguous export headers."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.kuma_gps_history_header_experiment import select_history_by_header
from tools.kuma_gps_history_source_experiment import select_history
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


DEMAND = 'FICT-BR-27'
VERSION = 'RV-12'
FIELDS = ('Demanda', 'Origem', 'Revisão', 'Campo', 'Valor')
LABELS = ('id da demanda', 'tipo de fonte', 'versão', 'campo técnico', 'referência')
RECORD = (DEMAND, 'histórico', VERSION, 'número do contrato anterior', '0007419-ET')


def table(columns, records, labels=FIELDS, *, extra=False):
    values = ['| ' + ' | '.join(labels[index] for index in columns) + (' | Nota |' if extra else ' |'),
              '| ' + ' | '.join(['---'] * (len(columns) + extra)) + ' |']
    values.extend('| ' + ' | '.join(row[index] for index in columns) + (' | conferido |' if extra else ' |')
                  for row in records)
    return values


def run(profile, previous, output):
    active, prior = read(profile), read(previous)
    if not prior['complete'] or not prior['fictional'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the verified raw-format history test')
    tool = Path(__file__).with_name('kuma_gps_history_source_experiment.py')
    if file_hash(tool) != prior['tool_sha256']:
        raise ValueError('The original history selector changed')
    layouts = (tuple(range(5)), (4, 1, 3, 0, 2), (2, 4, 1, 0, 3), (3, 0, 2, 1, 4), (0, 2, 1, 4, 3))
    cases = []

    def compare(name, lines, *, expected=None, reason=None):
        document = '\n'.join(lines)
        results = {}
        for arm, handler in (('baseline', select_history), ('candidate', select_history_by_header)):
            value = handler(document, 'sapContractNumber', DEMAND, VERSION)
            evidence = value.get('action', {}).get('historical', {})
            correct = (value.get('reason') == reason and evidence.get('value') == expected
                       and (not evidence or (evidence['quote'] == lines[int(evidence['source'].split()[-1]) - 1]
                                             and evidence['revision'] == VERSION and evidence['demand'] == DEMAND)))
            results[arm] = {'response': value, 'exact': correct}
        cases.append({'case': name, 'document': document, 'expected': expected, 'reason': reason, **results})

    wrong = ('FICT-BR-48', *RECORD[1:4], '0006390-ET')
    older = (*RECORD[:2], 'RV-11', RECORD[3], '0009810-ET')
    for index, columns in enumerate(layouts, 1):
        compare(f'layout-{index}', table(columns, (wrong, RECORD, older), LABELS, extra=index % 2 == 0), expected=RECORD[4])
    compare('duplicate-value', table(layouts[1], (RECORD, RECORD)), expected=RECORD[4])
    compare('legacy-headerless', table(layouts[0], (RECORD,))[2:], expected=RECORD[4])
    compare('valid-block-after-fenced-example', ['```md', *table(layouts[1], ((*RECORD[:4], '0001111-ET'),)),
                                               '```', '', *table(layouts[2], (RECORD,))], expected=RECORD[4])
    compare('fenced-only', ['```md', *table(layouts[0], (RECORD,)), '```'], reason='unsupported_export_format')
    compare('duplicate-role-header', table(layouts[0], (RECORD,), ('Demanda', 'Origem', 'Papel', 'Campo', 'Valor')),
            reason='unsupported_export_format')
    compare('unknown-header', table(layouts[0], (RECORD,), ('Código', 'Proprietário', 'Vigência', 'Nome', 'Dado')),
            reason='unsupported_export_format')
    compare('conflict', table(layouts[3], (RECORD, (*RECORD[:4], '0009525-ET'))), reason='ambiguous_source')
    compare('two-headers', [*table(layouts[1], (wrong,)), '', *table(layouts[4], (RECORD,))], expected=RECORD[4])
    compare('old-revision', table(layouts[1], (older,)), reason='no_matching_source')
    compare('unrelated-demand', table(layouts[4], (wrong,)), reason='no_matching_source')
    compare('role-alias', table(layouts[3], ((RECORD[0], 'histórica', *RECORD[2:]),), LABELS), expected=RECORD[4])
    retained = []
    for row in prior['cases']:
        candidate = select_history_by_header(row['document'], row['field'], 'FICT-AC-26', 'R-03')
        retained.append({'case': row['case'], 'exact': candidate == row['result']})
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'tool_sha256': file_hash(tool.with_name('kuma_gps_history_header_experiment.py')),
              'exact': {arm: sum(row[arm]['exact'] for row in cases) for arm in ('baseline','candidate')},
              'cases': cases, 'retained': retained}
    write_report(output, report)
    print(report['exact'], 'retained:', sum(row['exact'] for row in retained), '/', len(retained), flush=True)
    for row in cases:
        if not row['candidate']['exact']:
            print(row['case'], row['candidate']['response'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

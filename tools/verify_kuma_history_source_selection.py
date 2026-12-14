"""Verify selection from raw fictional lines before the active Kuma writes a reply."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.gps_interview import FIELDS
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_history_source_experiment import select_history
from tools.kuma_gps_interview_writer import write_unified_interviews
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


SAMPLES = (
    ('location', 'serviceLocation', 'Sala Caiena', 'Galpão Turquesa', 'Oficina Violeta'),
    ('duration', 'serviceDuration', '13 dias úteis', '21 dias corridos', '29 dias corridos'),
    ('contract', 'sapContractNumber', '00004910', '00004911', '00004190'),
    ('criterion', 'measurement', 'ficha M-11 com assinatura', 'folha M-01', 'ata R-11'),
    ('reference', 'references', 'DOC-CX-091 revisão 02', 'DOC-CX-019 revisão 02', 'DOC-CX-091 revisão 03'),
    ('family', 'familyCode', '0081.02-A', '0081.20-A', '00081.02-A'),
)


def raw_line(demand, role, revision, field, value, table=True):
    label = FIELDS[field][0]
    if table:
        return f'| {demand} | {role} | {revision} | {label} | {value} |'
    return f'Demanda: {demand}; Origem: {role}; Revisão: {revision}; Campo: {label}; Valor: {value}'


def run(profile, previous, output):
    active, prior = read(profile), read(previous)
    if not prior['complete'] or not prior['fictional'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the archived writing test on competing records')
    demand = 'FICT-AC-26'
    version = 'R-03'
    rows = []
    tasks = []

    def add(name, field, lines, expected_action, expected_value=None, expected_reason=None):
        source = '\n'.join(lines)
        result = select_history(source, field, demand, version)
        action = result.get('action', {})
        history = action.get('historical')
        exact = (result.get('reason') == expected_reason and action.get('action') == expected_action
                 and (history or {}).get('value') == expected_value)
        if history:
            exact = exact and history['quote'] in lines and history['revision'] == version and history['demand'] == demand
        rows.append({'case': name, 'field': field, 'document': source, 'expected_action': expected_action,
                     'expected_history': expected_value, 'expected_reason': expected_reason, 'result': result, 'exact': exact})
        if expected_action == 'confirm_historical_reference' and exact:
            tasks.append((rows[-1], (action, {'family': 'revisão de documentação técnica fictícia'})))

    for index, (name, field, value, unrelated, older) in enumerate(SAMPLES):
        add(name, field, [raw_line('FICT-AC-62', 'histórico', version, field, unrelated),
                          raw_line(demand, 'histórico', 'R-02', field, older),
                          raw_line(demand, 'histórico', version, field, value, table=index % 2 == 0),
                          raw_line(demand, 'minuta', version, field, unrelated)], 'confirm_historical_reference', value)
    field = 'serviceLocation'
    historical = raw_line(demand, 'histórico', version, field, 'Sala Caiena')
    opened = raw_line(demand, 'confirmado', version, field, 'Sala da demanda')
    proposed = raw_line(demand, 'proposta', version, field, 'Oficina da proposta')
    add('duplicate_same_value', field, [historical, historical], 'confirm_historical_reference', 'Sala Caiena')
    add('ambiguous_value', field, [historical, raw_line(demand, 'histórico', version, field, 'Sala ambígua')],
        None, expected_reason='ambiguous_source')
    add('different_field', field, [raw_line(demand, 'histórico', version, 'serviceDuration', '20 dias')],
        'request_missing', expected_reason='no_matching_source')
    add('different_demand', field, [raw_line('FICT-AC-62', 'histórico', version, field, 'Oficina Vizinha')],
        'request_missing', expected_reason='no_matching_source')
    add('different_revision', field, [raw_line(demand, 'histórico', 'R-01', field, 'Sala Cafuné')],
        'request_missing', expected_reason='no_matching_source')
    add('current_confirmed', field, [historical, opened], 'preserve_confirmed')
    add('proposal_pending', field, [historical, proposed], 'confirm_proposed_value', 'Sala Caiena')
    add('current_conflict', field, [historical, opened, proposed], 'resolve_conflict', 'Sala Caiena')
    add('free_form_unsupported', field, ['LR-230-A: sala grafite / notas da demanda antiga'],
        'request_missing', expected_reason='unsupported_export_format')

    runtime = UnifiedKuma.from_profile(profile, active)
    written = write_unified_interviews(runtime, [action for _, action in tasks], active['checkpoint_sha256'],
                                       normalize_history=True)
    for (row, (action, _)), text in zip(tasks, written, strict=True):
        row['writing'] = text
        row['exact'] = (row['exact'] and text['historical'] == action['historical']
                        and action['historical']['value'] in text['question'] and 'confirmed' not in text)
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous),
              'tool_sha256': file_hash(Path(__file__).with_name('kuma_gps_history_source_experiment.py')),
              'scope': 'Fictional raw exports with explicit demand and revision. Table and labeled lines only.',
              'passed': sum(row['exact'] for row in rows), 'writing_checks': len(written), 'cases': rows}
    write_report(output, report)
    print(f"Raw source selection and writing: {report['passed']}/{len(rows)}; wrote {len(written)} questions", flush=True)
    for row in rows:
        if not row['exact']:
            print(row['case'], row['expected_action'], row['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

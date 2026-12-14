"""Check literal historical identifiers through the active interview writer."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.gps_interview import next_interview_question
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_interview_writer import write_unified_interviews
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


HISTORY = (
    ('sapContractNumber', '00000071482000000039-A', 'restauro de maquetes ferroviárias'),
    ('sapContractNumber', 'SAP 000241/00009-B', 'limpeza de suportes de vidro'),
    ('sapContractNumber', 'OS 00007.040.002 rev. C', 'classificação de sedimentos cerâmicos'),
    ('sapContractNumber', '0000-XX/2026-R02A', 'inspeção de caixas de gravura'),
    ('familyCode', 'ET–000001/Ω-R03', 'conferência de quadros de distribuição'),
    ('familyCode', 'CAT_00000.00-RevQ', 'indexação de fotografias de laboratório'),
)


def run(profile, output):
    active = read(profile)
    runtime = UnifiedKuma.from_profile(profile, active)
    snapshots, inputs = [], []
    for index, (field, value, family) in enumerate(HISTORY):
        historical = {'value': value, 'source': f'contrato fictício arquivado {index + 1}', 'revision': '02-B'}
        fields = {field: {'historical': historical}}
        selected = next_interview_question(fields, [field])['action']
        snapshots.append((fields, deepcopy(fields)))
        inputs.append((selected, {'family': family}))
    before = write_unified_interviews(runtime, inputs, active['checkpoint_sha256'])
    after = write_unified_interviews(runtime, inputs, active['checkpoint_sha256'], normalize_history=True)
    cases = []
    for (fields, snapshot), (action, context), old, new in zip(snapshots, inputs, before, after, strict=True):
        identity = action['historical']['value']
        checks = {'exact_identifier': new['question'].count(identity) == 1,
                  'historical_source': new['historical'] == fields[action['field']]['historical'],
                  'confirmation': new['action'] == 'confirm_historical_reference' and new['question'].endswith('?')
                                  and 'histórico' in new['question'].casefold() and 'atual' in new['question'].casefold(),
                  'state_unchanged': fields == snapshot,
                  'neural_writing': new['writing'] == 'verified_learned_writer'}
        cases.append({'family': context['family'], 'value': identity, 'before': old, 'after': new,
                      'checks': checks, 'exact': all(checks.values())})
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'scope': 'Literal history fields and provenance in new fictional interview fixtures.',
              'benchmark_sha256': file_hash(Path(__file__)), 'cases': cases,
              'passed': sum(case['exact'] for case in cases),
              'same_question': sum(case['before']['question'] == case['after']['question'] for case in cases)}
    write_report(output, report)
    print(f"Historical identifiers: {report['passed']}/{len(cases)}, same question: {report['same_question']}", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

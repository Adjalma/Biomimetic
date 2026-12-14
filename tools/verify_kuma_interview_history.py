"""Measure the existing history retry on fresh, fictional interview states."""

from argparse import ArgumentParser
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.gps_interview import next_interview_question
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_interview_writer import interview_case
from tools.train_gps_workflow_writer import NAMES, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = (
    ('triagem de etiquetas de herbário', 'sala de conferência Santana'),
    ('conservação de discos de goma-laca', 'oficina de áudio Pireneus'),
    ('inventário de fichas ferroviárias', 'arquivo técnico do Pavilhão Cinza'),
    ('guarda de moldes de faiança', 'depósito de material cerâmico Jatobá'),
    ('análise de cadernos de meteorologia', 'laboratório de registros Ventania'),
    ('revisão de modelos de cartografia tátil', 'sala de protótipos Guapuruvu'),
)
HISTORICAL = (
    ('sapContractNumber', '000078314'),
    ('serviceDuration', '27 dias úteis após a liberação da oficina'),
    ('measurement', '3,5 m² vistoriados com laudo fotográfico'),
    ('serviceLocation', 'Galpão Antigo de Mapas'),
    ('references', 'IT-FICT-204, revisão 07'),
    ('familyCode', 'FICT-0019'),
)


def run(profile, output):
    settings = read(profile)
    runtime = UnifiedKuma.from_profile(profile, settings)
    fixtures, cases = {}, []
    for index, (family, place) in enumerate(FAMILIES, 1):
        for offset, (field, value) in enumerate(HISTORICAL, 1):
            key = f'{index}-{offset}'
            fact = {'value': value, 'source': f'ata fictícia encerrada {index:02d}',
                    'reference': {'date': '2024-07-09', 'revision': f'R{offset:02d}'}}
            fields = {'objectDescription': {'confirmed': {'value': family, 'source': 'demanda fictícia atual'}},
                      field: {'historical': fact}}
            before = deepcopy(fields)
            result = next_interview_question(fields, ['objectDescription', field])
            action = result['action']
            assert fields == before and action['historical'] == fact
            assert action['action'] == 'confirm_historical_reference' and 'confirmed' not in action
            assert result['confirmed'][0]['confirmed'] == fields['objectDescription']['confirmed']
            case = interview_case(action, {'family': family, 'place': place}, key)
            cases.append(case)
            fixtures[key] = {'case': asdict(case), 'state': before, 'interview': result}
    primary = runtime.write(cases, evaluate, NAMES)['answers']
    pending = [normalize_historical_case(case) for case in cases if primary[case.key]['answer'] is None]
    retry = runtime.evaluate_writer(pending, evaluate) if pending else {}
    sources_preserved, rendered = 0, 0
    for case in cases:
        key = case.key
        record = fixtures[key]
        first = primary[key]['answer']
        retried = retry.get(key, {}).get('answer')
        learned = first or retried
        question = learned or record['interview']['action']['question']
        assert case.values['H'] in question and question.endswith('?'), (key, question)
        assert record['interview']['action']['historical'] == record['state'][record['interview']['action']['field']]['historical']
        record.update(first=first, retry=retried, final_question=question,
                      writing='learned' if learned else 'verified_reference')
        rendered += learned is not None
        sources_preserved += 1
    write_report(output, {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'],
                          'families': len(FAMILIES), 'cases': len(cases), 'first': len(cases) - len(pending),
                          'rendered': rendered, 'sources_preserved': sources_preserved,
                          'recovered': rendered - (len(cases) - len(pending)), 'fixtures': fixtures})
    print(f'History interview drafting: {len(cases) - len(pending)} -> {rendered} / {len(cases)}')


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()

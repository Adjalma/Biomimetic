"""Check normalized historical prompts through the local interview writer."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.gps_interview import next_interview_question
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_interview_writer import _LEARNED_ACTIONS, write_unified_interviews
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


HISTORICAL = {
    'serviceLocation': ('Arquivo Açafrão', 'setor de triagem de catálogos'),
    'serviceDuration': ('19 dias após a vistoria', 'conferência de quadros'),
    'sapContractNumber': ('00078304-C', 'catalogação de placas'),
    'familyCode': ('FAM-FICTICIA-06', 'conservação de filtros'),
    'measurement': ('ficha antiga rubricada', 'organização de envelopes'),
    'requirements': ('duas conferências presenciais', 'oficina de guarda de amostras'),
}


def run(profile, source, output):
    active, prior = read(profile), read(source)
    if (not prior['complete'] or prior['promoted'] or not prior['fictional']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the completed reformulation comparison')
    interviews = []
    for field, (value, family) in HISTORICAL.items():
        confirmed = {'value': 'inventário do acervo', 'source': 'ata fictícia da demanda atual'}
        history = {'value': value, 'source': 'ficha fictícia encerrada'}
        interviews.append((field, {'objectDescription': {'confirmed': confirmed}, field: {'historical': history}}, family))
    interviews += [
        ('serviceLocation', {'serviceLocation': {'confirmed': {'value': 'Oficina Violeta', 'source': 'ata atual'},
                                                  'proposed': {'value': 'Arquivo Cinza', 'source': 'resposta de revisão'},
                                                  'historical': {'value': 'Sala Sardônica', 'source': 'acervo antigo'}}}, 'encadernação'),
        ('serviceDuration', {'serviceDuration': {}}, 'vistoria de mapas'),
        ('serviceLocation', {'serviceLocation': {'confirmed': {'value': 'Reserva Verde', 'source': 'ata atual'}}}, 'catálogo'),
    ]
    original = deepcopy(interviews)
    selected = [(next_interview_question(fields, list(fields)), {'family': family}) for _, fields, family in interviews]
    eligible = [index for index, (row, _) in enumerate(selected) if row['action']['action'] in _LEARNED_ACTIONS]
    runtime = UnifiedKuma.from_profile(profile, active)
    inputs = [(selected[index][0]['action'], selected[index][1]) for index in eligible]
    base = dict(zip(eligible, write_unified_interviews(runtime, inputs, active['checkpoint_sha256']), strict=True))
    trial = dict(zip(eligible, write_unified_interviews(runtime, inputs, active['checkpoint_sha256'], normalize_history=True), strict=True))
    results = []
    for index, ((field, fields, _), (selection, _)) in enumerate(zip(interviews, selected, strict=True)):
        action = selection['action']
        before, after = base.get(index, action), trial.get(index, action)
        historical = action['action'] == 'confirm_historical_reference'
        exact = (all(after.get(key) == value for key, value in action.items() if key != 'question')
                 and not any(k in after for k in ('document', 'draft')))
        if historical:
            value = fields[field]['historical']['value']
            exact &= (after['writing'] == 'verified_learned_writer' and value in after['question']
                      and 'histórico' in after['question'].lower() and ('atual' in after['question'] or 'nova' in after['question'])
                      and 'inventário do acervo' not in after['question']
                      and selection['confirmed'][0]['confirmed'] == fields['objectDescription']['confirmed'])
        else:
            exact &= before == after
        results.append({'field': field, 'source_state': fields, 'selection': selection,
                        'before': before, 'after': after, 'historical': historical, 'exact': exact})
    report = {'complete': interviews == original and all(row['exact'] for row in results),
              'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'cases': results, 'passed': sum(row['exact'] for row in results),
              'unchanged_state': interviews == original,
              'changed_wording': sum(row['before'].get('question') != row['after'].get('question') for row in results)}
    write_report(output, report)
    print(f"Historical interview normalization: {report['passed']}/{len(results)}. Wording changes: {report['changed_wording']}", flush=True)
    if not report['complete']:
        print([(row['field'], row['after']) for row in results if not row['exact']], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

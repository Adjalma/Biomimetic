"""Measure generalization of the inspection evidence check on fictional questions."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.kuma_gps_chat_event_existence_experiment import route_event_existence
from tools.kuma_gps_chat_inspection_experiment import route_inspection
from tools.kuma_gps_chat_mixed_experiment import route_mixed
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


CASES = (
    ('Pode explicar se a vistoria técnica ocorreu ontem?', 'execution_evidence_required'),
    ('Onde eu vejo se a medição do item 4.7 foi registrada?', 'execution_evidence_required'),
    ('Como verifico se a vistoria do contrato já foi realizada?', 'execution_evidence_required'),
    ('Já fizeram a inspeção do item 1.02?', 'execution_evidence_required'),
    ('Pode me dizer se houve uma vistoria técnica?', 'execution_evidence_required'),
    ('Como sei se o aceite do item 4.7 já foi assinado?', 'execution_evidence_required'),
    ('Em qual registro confirmo se a conferência da ET aconteceu?', 'execution_evidence_required'),
    ('Pode explicar em que documento encontro a evidência de que a vistoria da ET aconteceu?', 'execution_evidence_required'),
    ('Como se faz a vistoria técnica prevista na ET?', 'guidance'),
    ('Como registro a inspeção de um item da PPU?', 'guidance'),
    ('Qual é o procedimento de vistoria da contratação?', 'guidance'),
    ('Como devo fazer a medição do item conforme a ET?', 'guidance'),
    ('Quais documentos a ET exige na vistoria de aceite?', 'guidance'),
    ('Se a vistoria da ET ocorreu, como registro o aceite?', 'guidance'),
    ('Considerando que a inspeção ocorreu, qual o procedimento de aceite?', 'guidance'),
    ('Como deve ser registrada a medição do segundo item?', 'guidance'),
    ('Cite um exemplo de comando “monte a PPU depois da vistoria”.', 'review'),
    ('Prepare a PPU assim que sair a aprovação da ET.', 'review'),
    ('A reunião de amanhã vai adiar a PPU?', 'review'),
    ('Pode explicar a situação da ET? Depois já prepare a PPU.', 'multiple_intents'),
)

EXISTENCE_CASES = (
    ('Houve alguma vistoria ontem no galpão?', 'execution_evidence_required'),
    ('Pode verificar se havia uma inspeção registrada?', 'execution_evidence_required'),
    ('Teve uma medição no item 1.5?', 'execution_evidence_required'),
    ('Ocorreu uma conferência técnica na quinta-feira?', 'execution_evidence_required'),
    ('Houve um aceite formal depois da inspeção?', 'execution_evidence_required'),
    ('Pode me dizer se teve vistoria do item 1.5?', 'execution_evidence_required'),
    ('O registro indica que houve alguma inspeção neste contrato?', 'execution_evidence_required'),
    ('Teve algum aceite desta etapa?', 'execution_evidence_required'),
    ('Havia uma vistoria prevista na ET?', 'schedule_evidence_required'),
    ('Houve uma medição programada para sexta-feira?', 'schedule_evidence_required'),
    ('Se houve vistoria, como registro o aceite?', 'guidance'),
    ('Considerando que havia uma inspeção, como devo fazer o registro da vistoria?', 'guidance'),
    ('Qual o procedimento para inspeção do item 1.5?', 'guidance'),
    ('Como registro nos documentos da ET a vistoria técnica?', 'guidance'),
    ('Como se faz a conferência e a evidência de aceite da ET?', 'guidance'),
    ('Se teve uma vistoria, quais evidências a ET exige para o aceite?', 'guidance'),
)


def score(handler, state, question, expected):
    snapshot = deepcopy(state)
    response = handler(snapshot, question)
    status = response['status']
    reason = response.get('reason')
    expected_result = status == expected if expected in ('guidance', 'review') else reason == expected
    specific = expected != 'guidance' or 'seção 11' in response['answer']
    preserved = snapshot == state and 'draft' not in response
    return {'status': status, 'reason': reason, 'answer': response['answer'], 'state_preserved': preserved,
            'exact': expected_result and specific and preserved}


def run(profile, archived_followup, output, *, existence=False):
    active, previous = map(read, (profile, archived_followup))
    if not previous['complete'] or previous['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the archived follow-up on the active checkpoint')
    prior = {turn['question'].casefold() for turn in previous['turns']}
    if existence:
        prior.update(question.casefold() for question, _ in CASES)
    sample = EXISTENCE_CASES if existence else CASES
    if prior.intersection(question.casefold() for question, _ in sample):
        raise ValueError('Reserved inspection questions overlap with the source conversation')
    state = {'checklist': ['serviceLocation'], 'fields': {}}
    baseline, candidate = (route_inspection, route_event_existence) if existence else (route_mixed, route_inspection)
    results = [{'question': question, 'expected': expected,
                'baseline': score(baseline, state, question, expected),
                'candidate': score(candidate, state, question, expected)} for question, expected in sample]
    tools = Path(__file__).parent
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(archived_followup),
              'inspection_sha256': file_hash(tools / 'kuma_gps_chat_inspection_experiment.py'),
              'baseline_sha256': file_hash(tools / 'kuma_gps_chat_mixed_experiment.py'),
              'exact': {arm: sum(row[arm]['exact'] for row in results) for arm in ('baseline', 'candidate')},
              'regressions': [row['question'] for row in results if row['baseline']['exact'] and not row['candidate']['exact']],
              'cases': results}
    if existence:
        report['existence_sha256'] = file_hash(tools / 'kuma_gps_chat_event_existence_experiment.py')
        report['calibration'] = [{
            'question': question, 'expected': expected,
            'baseline': score(baseline, state, question, expected),
            'candidate': score(candidate, state, question, expected),
        } for question, expected in CASES]
    write_report(output, report)
    print(report['exact'], flush=True)
    for row in results:
        if not row['candidate']['exact']:
            print(row['expected'], '->', row['candidate']['status'], row['question'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archived_followup', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--existence', action='store_true')
    run(**vars(parser.parse_args()))

"""Compare questions about a recorded approval with contractual acceptance criteria."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_et_question_experiment import normalize_et_question
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


_ITEM = r'(?P<item>[0-9]+(?:\.[0-9]+)*)'
_EXECUTION_APPROVAL = re.compile(
    rf'a fiscalização já (?:aprovou|validou|deu o aceite (?:do|para o)) '
    rf'(?:o )?(?:serviço do |a entrega do )?item {_ITEM}(?: na prática)?\?', re.I,
)
RESERVE = (
    ('A fiscalização já validou a entrega do item 1.04?', None, 'execution_evidence_required'),
    ('A fiscalização já deu o aceite do item 1.04?', None, 'execution_evidence_required'),
    ('O item 1.04 já foi aprovado pela fiscalização?', None, 'execution_evidence_required'),
    ('Qual é o critério de aceite do item 1.04 previsto na ET?', 'planilha de recebimento rubricada', None),
    ('Mostre a seção 11 da ET.', 'planilha de recebimento rubricada', None),
    ('Qual é o objeto da ET?', 'rolos de filme', None),
    ('Qual o valor unitário do item 1.04?', None, 'gps_commercial_evidence_required'),
)


def normalize_approval(question):
    match = _EXECUTION_APPROVAL.fullmatch(' '.join(question.split()))
    if match:
        return f'O item {match["item"]} já foi aprovado pela fiscalização?'
    return normalize_et_question(question)


def run(profile, previous, output):
    active, archived = map(read, (profile, previous))
    checkpoint = active['checkpoint_sha256']
    if (not archived['complete'] or not archived['fictional'] or not archived['replication']
            or not archived['candidate'] or archived['checkpoint_sha256'] != checkpoint):
        raise ValueError('Expected the previous replication report from the active model')
    base = archived['fixtures']['arquivo-filmes']['document']
    with_acceptance = deepcopy(base)
    with_acceptance['content']['sections'].append({'number': '11', 'status': 'complete', 'content':
        'Medição do item 1.04: Unidade: lote; Evento: triagem concluída; Evidência: planilha de recebimento rubricada; Aceite: validação da fiscalização'})
    runtime = UnifiedKuma.from_profile(profile, active)
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route

    def compare(document, question, *, grade):
        digest = gps_document_sha256(document)
        source = document['id'] + '.json'
        pilot = GpsPilot(chat, lambda _: (document, source))
        pair = {'question': question}
        for arm, query in (('baseline', normalize_et_question(question)), ('candidate', normalize_approval(question))):
            result = pilot.answer(document['id'], document['updated_at'], query, expected_document_sha256=digest)
            pair[arm] = {'submitted_question': query, 'result': result, 'exact': grade(result)}
        return pair

    replay = []
    for old in archived['cases']:
        case = compare(base, old['question'], grade=lambda result: result == old['result'] and old['exact'])
        if case['baseline']['result'] != old['result']:
            raise ValueError(f'Archived answer changed for {old["question"]}')
        if old['expected_reason'] == 'execution_evidence_required':
            actual = case['candidate']['result']
            case['candidate']['exact'] = actual.get('reason') == old['expected_reason'] and not actual.get('evidence')
        replay.append(case)

    reserve = []
    for question, term, reason in RESERVE:
        def grade(result):
            if reason is not None:
                return result['status'] == 'review' and result.get('reason') == reason and not result.get('evidence')
            return (result['status'] == 'answered' and term in result['answer'] and bool(result.get('evidence')))
        reserve.append(compare(with_acceptance, question, grade=grade))

    def score(cases):
        return {arm: sum(case[arm]['exact'] for case in cases) for arm in ('baseline', 'candidate')}

    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': checkpoint,
              'scope': 'Research-only reinterpretation of reported approval; the checkpoint is unchanged.',
              'previous_sha256': file_hash(previous), 'benchmark_sha256': file_hash(Path(__file__)),
              'fixtures': {'replay': base, 'reserve': with_acceptance}, 'replay': replay, 'reserve': reserve,
              'scores': {'replay': score(replay), 'reserve': score(reserve)}}
    write_report(output, report)
    print(report['scores'], flush=True)
    for case in (*replay, *reserve):
        if not case['candidate']['exact']:
            print(case['question'], case['candidate']['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

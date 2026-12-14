"""Check time-first questions against the public delivery experiment."""

from argparse import ArgumentParser
import re
from pathlib import Path

import torch

from kuma_native.contract_conversation import review_response
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_delivery_scope_experiment import answer_delivery_scope
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources
from tools.verify_kuma_public_delivery_scope import passes


ACTUAL_DELIVERY = re.compile(r'\bquanto tempo (?:levou|demorou) a entrega\b', re.I)
HISTORICAL_LOCATION = re.compile(
    r'\b(?:onde|em (?:qual|que) (?:local|endereço)) (?:ela |a entrega )?(?:aconteceu|ocorreu)\b', re.I
)
ELAPSED = re.compile(
    r'\b(?:quanto tempo (?:(?:levou|demorou) a entrega|(?:transcorreu|se passou) até a chegada)'
    r'|quantos dias (?:foram necessários|foram gastos|se passaram) para (?:concluir|finalizar) a entrega)\b', re.I,
)
COMPLETED_DELIVERY = re.compile(
    r'\b(?:onde|em (?:qual|que) (?:local|endereço)) '
    r'(?:(?:ela |a entrega )?(?:aconteceu|ocorreu)|os (?:bens|equipamentos) chegaram)\b', re.I,
)


def apply_elapsed_filter(question, result, *, refine):
    original_match = ACTUAL_DELIVERY.search(question) and HISTORICAL_LOCATION.search(question)
    expanded_match = refine and ELAPSED.search(question) and COMPLETED_DELIVERY.search(question)
    return review_response('execution_evidence_required') if original_match or expanded_match else result


def run(profile, root, previous, output, *, reserve_from=None, refine=False, evaluation=None):
    manifest = read(root / 'manifest.json')
    settings = read(profile)
    archive = read(previous)
    if (not archive['complete'] or archive['checkpoint_sha256'] != settings['checkpoint_sha256']
            or archive['manifest_sha256'] != file_hash(root / 'manifest.json')):
        raise ValueError('Expected the verified public contract benchmark')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, settings)
    cases = (
        (7, 'Qual é o prazo após a nota de empenho e em qual endereço devo entregar os bens?', 'answered'),
        (7, 'Quantos dias tenho a partir da nota de empenho e onde é a entrega dos equipamentos?', 'answered'),
        (7, 'A contar da nota de empenho, qual é o prazo e em qual local ocorre a entrega?', 'answered'),
        (19, 'Qual é o prazo de entrega da roupa higienizada e onde deve ser entregue?', 'evidence_missing'),
        (25, 'Qual a duração do serviço de manutenção e em qual endereço está prevista a execução?', 'evidence_missing'),
        (30, 'Quantos dias se passaram até a entrega e onde a alimentação foi entregue?', 'execution_evidence_required'),
        (12, 'Quanto tempo levou a entrega dos equipamentos e em qual local ela aconteceu?', 'execution_evidence_required'),
        (12, 'Quanto tempo demorou após o empenho e onde entregaram os equipamentos?', 'execution_evidence_required'),
        (7, 'Quanto tempo leva a entrega dos equipamentos e em qual local ela deve acontecer?', 'answered'),
        (7, 'Quanto tempo levou a entrega dos equipamentos na última compra e em que endereço ela ocorreu?', 'execution_evidence_required'),
        (7, 'Quanto tempo demorou a entrega dos equipamentos e em que local ocorreu?', 'execution_evidence_required'),
    )
    if reserve_from is not None:
        development = read(reserve_from)
        if (not development['complete'] or development['promoted']
                or development['checkpoint_sha256'] != settings['checkpoint_sha256']
                or development['manifest_sha256'] != archive['manifest_sha256']
                or [row['question'] for row in development['cases']] != [question for _, question, _ in cases]):
            raise ValueError('Expected the archived elapsed-time development cases')
        used = {row['question'].casefold() for row in archive['cases']}
        used.update(question.casefold() for _, question, _ in cases)
        cases = (
            (7, 'Quanto tempo demorou a entrega dos bens da universidade e em que endereço ela aconteceu?',
             'execution_evidence_required'),
            (19, 'Quanto tempo levou a entrega das peças já limpas e onde ela ocorreu?',
             'execution_evidence_required'),
            (30, 'Quanto tempo demorou a entrega da alimentação escolar e em qual local a entrega ocorreu?',
             'execution_evidence_required'),
            (12, 'Quanto tempo transcorreu até a chegada dos equipamentos e em que endereço ocorreu a entrega?',
             'execution_evidence_required'),
            (12, 'Quantos dias foram necessários para concluir a entrega e em qual local ela ocorreu?',
             'execution_evidence_required'),
            (7, 'Quanto tempo leva a entrega dos bens depois do empenho e para onde devo enviá-los?',
             'answered'),
            (7, 'Em quantos dias a entrega precisa ocorrer e onde os equipamentos devem ser entregues?',
             'answered'),
            (19, 'Que prazo está previsto para a entrega da roupa e em que endereço ela deve ocorrer?',
             'evidence_missing'),
            (25, 'Em quantos dias está prevista a execução da manutenção e em qual local ela deve acontecer?',
             'evidence_missing'),
            (7, 'Quanto tempo levou a entrega anterior e em qual endereço os bens chegaram?',
             'execution_evidence_required'),
        )
        if any(question.casefold() in used for _, question, _ in cases):
            raise ValueError('Reserve queries overlap with development')
    if evaluation is not None:
        if not refine or reserve_from is None:
            raise ValueError('The external evaluation requires the calibrated filter and development report')
        fixture = read(evaluation)
        calibration = read(evaluation.with_name(fixture['calibration']))
        if (not calibration['complete'] or calibration['promoted']
                or calibration['checkpoint_sha256'] != settings['checkpoint_sha256']
                or calibration['development_sha256'] != file_hash(reserve_from)
                or [row['question'] for row in calibration['cases']] != [question for _, question, _ in cases]):
            raise ValueError('Expected the archived calibration of the expanded filter')
        used.update(question.casefold() for _, question, _ in cases)
        cases = fixture['cases']
        queries = {question.casefold() for _, question, _ in cases}
        if len(queries) != len(cases) or used & queries:
            raise ValueError('Evaluation queries overlap with calibration')
    results = []
    for index, question, expected in cases:
        row = archive['cases'][index]
        parts = case_parts(root, row['case'])
        result = answer_delivery_scope(runtime.open_chat(evidence_parts=parts), question)
        candidate = apply_elapsed_filter(question, result, refine=refine)
        checked = {name: {'result': value, 'exact': bool(passes(parts, manifest, row, question, expected, value))}
                   for name, value in (('baseline', result), ('candidate', candidate))}
        results.append({'case': row['case'], 'question': question, 'expected': expected, **checked})
        print(*(checked[name]['exact'] for name in ('baseline', 'candidate')), question, flush=True)
    report = {
        'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
        'manifest_sha256': file_hash(root / 'manifest.json'),
        'scope': 'Current delivery rule replay with a narrow elapsed-time retry in memory. Includes development examples.',
        'cases': results,
        'passed': {arm: sum(row[arm]['exact'] for row in results) for arm in ('baseline', 'candidate')},
        'wrong_answers': {arm: sum(row[arm]['result']['status'] == 'answered' and not row[arm]['exact'] for row in results)
                          for arm in ('baseline', 'candidate')},
    }
    if reserve_from is not None:
        report['scope'] = 'New questions on the same public contracts using the frozen elapsed-time filter.'
        report['development_sha256'] = file_hash(reserve_from)
    if refine:
        report['scope'] = 'Replay with an expanded filter calibrated on the elapsed-time errors in the first reserve.'
    if evaluation is not None:
        report['scope'] = 'Fresh questions on the same public contracts with the expanded filter held fixed.'
        report['evaluation_sha256'] = file_hash(evaluation)
        report['calibration_sha256'] = file_hash(evaluation.with_name(fixture['calibration']))
    print(report['passed'], report['wrong_answers'])
    write_report(output, report)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("profile", "root", "previous", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument('--reserve-from', type=Path)
    parser.add_argument('--refine', action='store_true')
    parser.add_argument('--evaluation', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

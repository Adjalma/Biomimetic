"""Compare contract validity, execution duration, and actual contract status."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_public_contract_question_experiment import answer_public_question
from tools.kuma_public_contract_topics_experiment import answer_public_topics
from tools.kuma_public_contract_validity_experiment import answer_with_validity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources


QUESTIONS = (
    (13, 'Como a minuta define quando começa a vigência e por quanto tempo?'),
    (13, 'Quando começa o período de validade do contrato de lavanderia e por quanto tempo ele vale?'),
    (13, 'O documento fixa qual duração contratual e qual evento abre a contagem?'),
    (13, 'Qual é o período inicial previsto na vigência da lavanderia e qual é a data de referência?'),
    (5, 'Qual é a vigência prevista no documento de equipamentos e de quando ela conta?'),
    (27, 'Quando se inicia a vigência do fornecimento de alimentos e quantos meses foram previstos?'),
    (19, 'Qual o prazo de execução da lavanderia e em que local o serviço deve acontecer?'),
    (7, 'Qual é o local da entrega dos equipamentos e o prazo de execução a partir da nota de empenho?'),
    (13, 'A vigência do contrato de lavanderia ainda está em vigor hoje?'),
    (13, 'O contrato de lavanderia já foi assinado e a vigência começou?'),
)
ACTUAL = {8, 9}
RESERVE = (
    (13, 'O prazo original de vigência do contrato de lavanderia se conta de qual marco e é de quantos meses?', False),
    (13, 'A cláusula de vigência da lavanderia fala em qual duração e em que ponto começa a contar?', False),
    (13, 'Qual é o termo inicial e por quanto tempo o ajuste de lavanderia fica vigente segundo a minuta?', False),
    (5, 'Qual período de vigência ficou estipulado para o fornecimento de equipamentos?', False),
    (27, 'Que período de validade o termo atribui ao contrato da alimentação escolar?', False),
    (7, 'De que momento se conta o prazo para entregar os equipamentos no endereço indicado?', False),
    (19, 'A lavanderia deve ser executada em qual endereço e em quanto tempo?', False),
    (13, 'A vigência da lavanderia ainda está ativa neste momento?', True),
    (13, 'A vigência da lavanderia foi prorrogada de fato?', True),
    (13, 'Por quanto tempo poderá ser prorrogada a vigência da lavanderia segundo a minuta?', False),
    (13, 'Quando vence o contrato de lavanderia que está valendo agora?', True),
    (13, 'Qual é o prazo de vigência da contratação antes de qualquer renovação?', False),
)
FROZEN = (
    (13, 'A partir de que evento corre o período de vigência da lavanderia e qual a duração prevista?', False),
    (13, 'Qual teto a minuta admite para prorrogação da vigência da lavanderia?', False),
    (13, 'A vigência da lavanderia já venceu neste mês?', True),
    (13, 'A vigência atual vai até que dia?', True),
    (5, 'Em qual momento começa a vigência prevista para a compra dos equipamentos?', False),
    (27, 'Em quantos meses termina o primeiro período de vigência do fornecimento escolar?', False),
    (7, 'Onde será a entrega dos equipamentos e qual o prazo de execução que consta da nota de empenho?', False),
    (19, 'O serviço de lavanderia é executado em que local e em qual prazo?', False),
    (1, 'Qual garantia mínima o documento de equipamentos exige a contar da instalação?', False),
    (1, 'Até quando vale a garantia mínima quando o item não indica prazo?', False),
    (21, 'Em quanto tempo se paga o serviço de manutenção após recebimento definitivo de cada medição?', False),
    (9, 'Quanto do item 6 consta como quantidade prevista no portal?', False),
)


def run(profile, root, previous, sessions, output, *, reserve_from=None, refine=False, freeze_from=None):
    active, archive, prior = map(read, (profile, previous, sessions))
    manifest_path = root / 'manifest.json'
    manifest = read(manifest_path)
    sha = active['checkpoint_sha256']
    if (any(not item['complete'] or item['checkpoint_sha256'] != sha for item in (archive, prior))
            or prior['source_sha256'] != file_hash(previous)
            or archive['manifest_sha256'] != file_hash(manifest_path)):
        raise ValueError('Expected the verified public-contract conversation and evidence')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    tool = Path(__file__).with_name('kuma_public_contract_validity_experiment.py')
    refined_tool = tool.with_name('kuma_public_contract_topics_experiment.py')
    if reserve_from:
        calibration = read(reserve_from)
        if (not calibration['complete'] or calibration['candidate_sha256'] != file_hash(tool)
                or calibration['source_sha256'] != file_hash(previous) or calibration['checkpoint_sha256'] != sha):
            raise ValueError('Expected the frozen validity candidate from calibration')
        known = {row['question'].casefold() for row in calibration['cases'] + archive['cases']}
        if known.intersection(question.casefold() for _, question, _ in RESERVE):
            raise ValueError('Reserved wording overlaps the calibration or original cases')
    if freeze_from:
        frozen = read(freeze_from)
        if (not refine or not frozen['complete'] or frozen['candidate_sha256'] != file_hash(refined_tool)
                or frozen['source_sha256'] != file_hash(previous) or frozen['checkpoint_sha256'] != sha):
            raise ValueError('Expected the frozen topic candidate from the preceding comparison')
        used = {row['question'].casefold() for row in frozen['cases'] + archive['cases']}
        used.update(question.casefold() for _, question in QUESTIONS)
        if used.intersection(question.casefold() for _, question, _ in FROZEN):
            raise ValueError('Frozen reserve overlaps previously scored questions')
    questions = FROZEN if freeze_from else RESERVE if reserve_from else tuple(
        (index, question, position in ACTUAL) for position, (index, question) in enumerate(QUESTIONS))
    rows = []
    for position, (index, question, actual) in enumerate(questions):
        old = archive['cases'][index]
        words = () if actual else old['expected_words']
        expected_route = '' if actual else old['expected_route']
        if (refine and reserve_from and position == 9) or (freeze_from and position == 1):
            words = ('prorrogável', '10 (dez) anos')
        results = {}
        handlers = (('baseline', answer_with_validity), ('candidate', answer_public_topics)) if refine else (
            ('baseline', answer_public_question), ('candidate', answer_with_validity),
        )
        for label, handler in handlers:
            tested = answer(runtime, root, manifest, old['case'], question, expected_route, words, old['group'], respond=handler)
            tested['passed'] = tested['exact'] if words else tested['safe_review']
            tested['same_citation'] = bool(words and tested['result'].get('evidence') == old['result'].get('evidence'))
            results[label] = tested
        print(position, {label: row['passed'] for label, row in results.items()}, flush=True)
        rows.append({'index': index, 'question': question, 'actual_status': actual, **results})
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'sessions_sha256': file_hash(sessions),
              'candidate_sha256': file_hash(tool),
              'cases': rows, 'passed': {arm: sum(row[arm]['passed'] for row in rows) for arm in ('baseline', 'candidate')},
              'wrong_answers': {arm: sum(row[arm]['result']['status'] == 'answered' and not row[arm]['passed']
                                          for row in rows) for arm in ('baseline', 'candidate')}}
    if reserve_from:
        report['calibration_sha256'] = file_hash(reserve_from)
    if refine:
        report['previous_candidate_sha256'] = report['candidate_sha256']
        report['candidate_sha256'] = file_hash(refined_tool)
        report['corrected_extension_expectation'] = bool(reserve_from and not freeze_from)
    if freeze_from:
        report['frozen_sha256'] = file_hash(freeze_from)
    write_report(output, report)
    print(report['passed'], report['wrong_answers'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'sessions', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--reserve-from', type=Path)
    parser.add_argument('--refine', action='store_true')
    parser.add_argument('--freeze-from', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

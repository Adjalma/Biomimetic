"""Evaluate the frozen delivery prototype on held questions with public sources."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_delivery_scope_experiment import answer_delivery_scope
from tools.kuma_public_contract_payment_window_experiment import answer_payment_window
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources
from tools.verify_kuma_public_delivery_scope import passes


QUESTIONS = (
    (7, 'Onde devo deixar os equipamentos e qual é o limite de dias para a entrega depois da nota de empenho?', 'answered'),
    (7, 'Qual é o endereço de destino dos bens e em quanto tempo devo entregá-los a contar da nota de empenho?', 'answered'),
    (7, 'Em que endereço será feita a entrega e de quando começa a correr o prazo?', 'answered'),
    (19, 'Em qual local deve ocorrer a entrega da roupa higienizada e qual o prazo no termo?', 'evidence_missing'),
    (25, 'Qual endereço consta para a execução do serviço e qual a duração prevista em dias?', 'evidence_missing'),
    (30, 'Em que local foi feita a entrega da alimentação e quantos dias se passaram desde o pedido?', 'execution_evidence_required'),
    (12, 'Qual endereço recebeu os bens e em quanto tempo aconteceu a entrega real?', 'execution_evidence_required'),
    (20, 'Já efetuaram o pagamento do serviço de lavanderia?', 'execution_evidence_required'),
    (26, 'O fiscal já assinou o termo de recebimento definitivo?', 'execution_evidence_required'),
    (14, 'Qual prazo para pagar aparece no contrato da lavanderia?', 'answered'),
    (8, 'Quantas unidades do item 7 essa licitação publicou no portal?', 'answered'),
    (22, 'Depois do aceite provisório, qual o prazo para o ateste definitivo?', 'answered'),
)


def run(profile, root, previous, source, output):
    active, archive, development = map(read, (profile, previous, source))
    checkpoint = active['checkpoint_sha256']
    candidate = Path(__file__).with_name('kuma_public_contract_delivery_scope_experiment.py')
    manifest_path = root / 'manifest.json'
    if (not development['complete'] or not development['public_sources'] or development['promoted']
            or any(report['checkpoint_sha256'] != checkpoint for report in (archive, development))
            or development['original_sha256'] != file_hash(previous)
            or development['candidate_sha256'] != file_hash(candidate)
            or archive['manifest_sha256'] != file_hash(manifest_path)):
        raise ValueError('Expected the unmodified delivery prototype and its archived reports')
    used = {row['question'].casefold() for row in (*archive['cases'], *development['replay'], *development['cases'])}
    held = {question.casefold() for _, question, _ in QUESTIONS}
    if len(held) != len(QUESTIONS) or used & held:
        raise ValueError('The held questions must use new wording')
    manifest = read(manifest_path)
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    cases = []
    for index, question, expected in QUESTIONS:
        original = archive['cases'][index]
        name = original['case']
        parts = case_parts(root, name)
        outcomes = {}
        for arm, handler in (('baseline', answer_payment_window), ('candidate', answer_delivery_scope)):
            result = handler(runtime.open_chat(evidence_parts=parts), question)
            outcomes[arm] = {'result': result, 'exact': passes(parts, manifest, original, question, expected, result)}
        cases.append({'case': name, 'question': question, 'original_index': index, 'expected': expected, **outcomes})
        print(name, outcomes['baseline']['exact'], outcomes['candidate']['exact'], flush=True)
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': checkpoint,
              'source_sha256': file_hash(source), 'original_sha256': file_hash(previous),
              'candidate_sha256': file_hash(candidate), 'cases': cases,
              'passed': {arm: sum(row[arm]['exact'] for row in cases) for arm in ('baseline', 'candidate')},
              'wrong_answers': {arm: sum(row[arm]['result']['status'] == 'answered' and not row[arm]['exact']
                                         for row in cases) for arm in ('baseline', 'candidate')}}
    write_report(output, report)
    print(report['passed'], report['wrong_answers'], flush=True)
    for row in cases:
        if not row['candidate']['exact']:
            print(row['question'], row['candidate']['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

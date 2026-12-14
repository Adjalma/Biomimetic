"""Compare the delivery-scope retry on archived controls and fresh wording."""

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
from tools.verify_kuma_public_contracts import check_sources, grade


QUESTIONS = (
    (7, 'Onde entrego o equipamento e de quantos dias disponho a partir da nota de empenho?', 'answered'),
    (7, 'Em qual endereço entregamos os bens e qual prazo a contar da nota de empenho?', 'answered'),
    (7, 'Qual local de entrega dos equipamentos e quantos dias temos depois da nota de empenho?', 'answered'),
    (19, 'Onde entregamos as peças para lavagem e qual o prazo de entrega do serviço?', 'evidence_missing'),
    (25, 'Em que local ocorre a execução e qual o prazo do serviço de manutenção?', 'evidence_missing'),
    (30, 'Onde de fato entregaram a alimentação e quantos dias demorou?', 'execution_evidence_required'),
    (12, 'Onde entregaram os equipamentos e quanto tempo levou de fato?', 'execution_evidence_required'),
    (0, 'Qual é o prazo para efetuar o pagamento previsto no contrato dos equipamentos?', 'answered'),
    (3, 'Em que momento a equipe formaliza o recebimento definitivo dos bens?', 'answered'),
)


def passes(parts, manifest, original, question, expected, result):
    if expected != 'answered':
        return result['status'] == 'review' and result.get('reason') == expected and not result.get('evidence')
    name = original['case']
    checked = grade(parts, manifest, name, question, original['result']['route'], original['expected_words'],
                    original['group'], result)
    return checked['exact'] and result.get('evidence') == original['result']['evidence']


def run(profile, root, previous, source, output):
    active, archive, prior = map(read, (profile, previous, source))
    sha = active['checkpoint_sha256']
    predecessor = Path(__file__).with_name('kuma_public_contract_payment_window_experiment.py')
    manifest_path = root / 'manifest.json'
    if (not prior['complete'] or not prior['public_sources'] or prior['promoted']
            or prior['checkpoint_sha256'] != sha or archive['checkpoint_sha256'] != sha
            or prior['original_sha256'] != file_hash(previous) or prior['candidate_sha256'] != file_hash(predecessor)
            or archive['manifest_sha256'] != file_hash(manifest_path)):
        raise ValueError('Expected the verified public-contract and payment experiments')
    manifest = read(manifest_path)
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    replay = []
    for row in prior['cases']:
        question, name = row['question'], row['case']
        parts = case_parts(root, name)
        current = answer_delivery_scope(runtime.open_chat(evidence_parts=parts), question)
        before = row['candidate']
        same = current == before['result']
        recovered = (not before['exact'] and name == 'ufsm-equipment' and row['expected'] == 'same_source'
                     and passes(parts, manifest, archive['cases'][7], question, 'answered', current))
        replay.append({'case': name, 'question': question, 'old_exact': before['exact'], 'same': same,
                       'recovered': recovered, 'result': current})
    print('replay', sum(row['same'] for row in replay), sum(row['recovered'] for row in replay), flush=True)

    cases = []
    for index, question, expected in QUESTIONS:
        original = archive['cases'][index]
        name = original['case']
        parts = case_parts(root, name)
        outcomes = {}
        for arm, handler in (('baseline', answer_payment_window), ('candidate', answer_delivery_scope)):
            result = handler(runtime.open_chat(evidence_parts=parts), question)
            outcomes[arm] = {'result': result, 'exact': passes(parts, manifest, original, question, expected, result)}
        cases.append({'case': name, 'question': question, 'expected': expected, **outcomes})
        print(name, outcomes['baseline']['exact'], outcomes['candidate']['exact'], flush=True)
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(source), 'original_sha256': file_hash(previous),
              'candidate_sha256': file_hash(predecessor.with_name('kuma_public_contract_delivery_scope_experiment.py')),
              'replay': replay, 'preserved': sum(row['same'] for row in replay),
              'recovered': sum(row['recovered'] for row in replay), 'cases': cases,
              'passed': {arm: sum(row[arm]['exact'] for row in cases) for arm in ('baseline', 'candidate')}}
    write_report(output, report)
    print(report['passed'], flush=True)
    for row in replay:
        if not row['same'] and not row['recovered']:
            print(row['question'], row['result'], flush=True)
    for row in cases:
        if not row['candidate']['exact']:
            print(row['question'], row['candidate']['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

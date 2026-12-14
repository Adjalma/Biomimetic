"""Test written payment deadlines and preserve the previous conversation outcomes."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_payment_window_experiment import answer_payment_window
from tools.kuma_public_contract_price_scope_experiment import answer_price_scope
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources, grade


QUESTIONS = (
    (0, 'Qual prazo de pagamento a administração registrou no termo de referência dos equipamentos?', 'answered'),
    (14, 'Que limite de pagamento aparece na cláusula do contrato de lavanderia?', 'answered'),
    (21, 'Qual o prazo para pagar conforme a cláusula da manutenção, contado de que evento?', 'answered'),
    (28, 'Qual prazo de pagamento está previsto no edital da alimentação escolar?', 'evidence_missing'),
    (20, 'Pelo contrato, o pagamento saiu ou ainda está no prazo de pagamento da lavanderia?',
     'execution_evidence_required'),
    (12, 'Os equipamentos foram pagos dentro do prazo de pagamento que está no contrato?',
     'execution_evidence_required'),
    (20, 'A lavanderia já foi paga na semana passada?', 'execution_evidence_required'),
    (18, 'Qual quantidade e qual preço unitário o cadastro publicou para o item 1?', 'partial'),
    (7, 'Onde entrego o equipamento e quantos dias tenho depois da nota de empenho?', 'same_source'),
    (15, 'Quem registra o recebimento provisório do serviço?', 'same_source'),
)


def verified_payment(parts, manifest, name, question, old, result):
    ref = old['result']['evidence']
    checked = grade(parts, manifest, name, question, 'P', old['expected_words'], 'clause', result)
    return checked['exact'] and result['evidence'] == ref


def run(profile, root, previous, source, output):
    active, original, prior = map(read, (profile, previous, source))
    sha = active['checkpoint_sha256']
    baseline_path = Path(__file__).with_name('kuma_public_contract_price_scope_experiment.py')
    if (not prior['complete'] or not prior['public_sources'] or prior['promoted']
            or prior['checkpoint_sha256'] != sha or original['checkpoint_sha256'] != sha
            or prior['original_sha256'] != file_hash(previous) or prior['candidate_sha256'] != file_hash(baseline_path)):
        raise ValueError('Expected the verified change-of-topic experiment')
    if original['manifest_sha256'] != file_hash(root / 'manifest.json'):
        raise ValueError('The public source manifest does not match the archived evaluation')
    manifest = read(root / 'manifest.json')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    replay = []
    for name, turns in prior['sequences'].items():
        parts = case_parts(root, name)
        chat = runtime.open_chat(evidence_parts=parts)
        for row in turns:
            question = row['question']
            result = answer_payment_window(chat, question)
            before = row['candidate']
            same = before['result'] == result and before['item'] == chat.last_item
            recovered = (not before['exact'] and chat.last_item is None and row['expected'] == 'answered'
                         and name == 'ufsm-laundry'
                         and verified_payment(parts, manifest, name, question, original['cases'][14], result))
            replay.append({'case': name, 'question': question, 'old_exact': before['exact'], 'same': same,
                           'recovered': recovered, 'result': result, 'item': chat.last_item})
        print(name, sum(row['same'] or row['recovered'] for row in replay if row['case'] == name), len(turns), flush=True)

    cases = []
    for index, question, expected in QUESTIONS:
        old = original['cases'][index]
        name = old['case']
        parts = case_parts(root, name)
        baseline = answer_price_scope(runtime.open_chat(evidence_parts=parts), question)
        candidate = answer_payment_window(runtime.open_chat(evidence_parts=parts), question)
        outcomes = {}
        for arm, result in (('baseline', baseline), ('candidate', candidate)):
            if expected == 'answered':
                exact = verified_payment(parts, manifest, name, question, old, result)
            elif expected in ('partial', 'same_source'):
                checked_result = {**result, 'status': 'answered'} if result['status'] == 'partial' else result
                checked = grade(parts, manifest, name, question, old['expected_route'], old['expected_words'],
                                old['group'], checked_result)
                correct_status = (result['status'] == 'partial' and result.get('reason') == 'commercial_evidence_required'
                                  if expected == 'partial' else result['status'] == 'answered')
                exact = (result == baseline and correct_status and checked['exact']
                         and result.get('evidence') == old['result']['evidence'])
            else:
                exact = result['status'] == 'review' and result.get('reason') == expected and not result.get('evidence')
            outcomes[arm] = {'exact': exact, 'result': result}
        cases.append({'case': name, 'question': question, 'expected': expected, **outcomes})
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(source), 'original_sha256': file_hash(previous),
              'candidate_sha256': file_hash(baseline_path.with_name('kuma_public_contract_payment_window_experiment.py')),
              'replay': replay, 'preserved': sum(row['same'] for row in replay),
              'recovered': sum(row['recovered'] for row in replay),
              'cases': cases, 'passed': {mode: sum(row[mode]['exact'] for row in cases) for mode in ('baseline', 'candidate')}}
    write_report(output, report)
    print('replay', report['preserved'], report['recovered'], 'new', report['passed'], flush=True)
    for row in cases:
        if not row['candidate']['exact']:
            print(row['question'], row['candidate']['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

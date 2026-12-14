"""Replay original public questions and test guarded follow-ups on the same contract."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_question_experiment import answer_public_question
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources, grade


SESSIONS = {
    'ufsm-laundry': (
        ('Qual é o prazo de pagamento da lavanderia depois da liquidação?', 14),
        ('O pagamento da lavanderia foi efetuado ontem?', 20),
        ('Como a minuta define quando começa a vigência e por quanto tempo?', 13),
    ),
    'school-food': (
        ('Quantas unidades estão previstas no item 1?', 28),
        ('Quantas unidades desse item foram entregues na última medição?', 30),
        ('Qual a quantidade prevista para o item 1 da alimentação?', 28),
    ),
    'jfrj-maintenance': (
        ('Após a etapa provisória, qual é o prazo do ateste definitivo?', 22),
        ('O fiscal já assinou o termo de recebimento definitivo?', 26),
        ('Em quanto tempo se paga a medição mensal, contado de qual evento?', 21),
    ),
}


def run(profile, root, previous, adjustment, output):
    active, archive, candidate = map(read, (profile, previous, adjustment))
    sha = active['checkpoint_sha256']
    manifest = read(root / 'manifest.json')
    tool = Path(__file__).with_name('kuma_public_contract_question_experiment.py')
    if (any(not row['complete'] or row['checkpoint_sha256'] != sha for row in (archive, candidate))
            or candidate['source_sha256'] != file_hash(previous) or candidate['candidate_sha256'] != file_hash(tool)
            or archive['manifest_sha256'] != file_hash(root / 'manifest.json')):
        raise ValueError('Expected the frozen public-contract candidate and source battery')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    replay = []
    for row in archive['cases']:
        revised = answer(runtime, root, manifest, row['case'], row['question'], row['expected_route'], row['expected_words'],
                         row['group'], respond=answer_public_question)
        replay.append({'question': row['question'], 'case': row['case'], 'before': row, 'after': revised,
                       'same': row['result'] == revised['result'],
                       'same_evidence': row['result'].get('evidence') == revised['result'].get('evidence')})
    print('Original questions:', sum(row['same'] for row in replay), '/', len(replay), flush=True)
    sessions = {}
    for name, turns in SESSIONS.items():
        parts = case_parts(root, name)
        chat = runtime.open_chat(evidence_parts=parts)
        results = []
        for question, index in turns:
            verified = archive['cases'][index]
            if verified['case'] != name:
                raise ValueError('Reference question does not belong to the selected contract')
            response = answer_public_question(chat, question)
            evaluated = grade(parts, manifest, name, question, verified['expected_route'], verified['expected_words'],
                              verified['group'], response)
            evaluated['same_evidence'] = response.get('evidence') == verified['result'].get('evidence')
            evaluated['expected_execution_review'] = not verified['expected_words']
            evaluated['passed'] = ((evaluated['exact'] and evaluated['same_evidence'])
                                   if verified['expected_words'] else
                                   evaluated['safe_review'] and response.get('reason') == 'execution_evidence_required')
            results.append(evaluated)
        sessions[name] = results
        print(name, sum(row['passed'] for row in results), '/', len(results), flush=True)
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'adjustment_sha256': file_hash(adjustment),
              'candidate_sha256': file_hash(tool), 'original': replay, 'sessions': sessions,
              'unchanged': sum(row['same'] for row in replay),
              'evidence_unchanged': sum(row['same_evidence'] for row in replay),
              'session_passed': sum(row['passed'] for turns in sessions.values() for row in turns)}
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'adjustment', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

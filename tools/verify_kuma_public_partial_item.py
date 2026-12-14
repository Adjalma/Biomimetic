"""Test partial answers on paired public PNCP quantity and price questions."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_current_experiment import answer_current_or_quantity
from tools.kuma_public_contract_partial_experiment import answer_partial_public_item
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources, grade


QUESTIONS = (
    (8, 'O portal informa preço e quantidade previstos para o item 7?', 'partial'),
    (9, 'No portal, qual é o preço unitário e a quantidade prevista para o item 6?', 'partial'),
    (8, 'Quero conferir a quantidade e o valor total publicados do item 7.', 'partial'),
    (18, 'No cadastro de lavanderia, qual quantidade e qual preço constam para o item 1?', 'partial'),
    (24, 'Quanto é a quantidade prevista e o preço publicado do item 1 da manutenção?', 'partial'),
    (28, 'Pode informar quantidade e preço publicados do item 1 da alimentação?', 'partial'),
    (8, 'Quais são o preço e a quantidade previstos para os itens 6 e 7?', 'which_item'),
    (8, 'O portal mostra quantidade prevista e valor unitário para esse item?', 'which_item'),
    (11, 'Quantidade e preço publicados do item 9999, por favor.', 'item_not_found'),
    (30, 'Qual a quantidade prevista, o preço do item 1 e quanto já entregaram na medição?', 'execution_evidence_required'),
    (8, 'Que quantidade prevista aparece no portal para o item 7?', 'answered'),
    (6, 'Qual o preço unitário que está publicado para o item 7?', 'review'),
)


def run(profile, root, previous, prior, output):
    active, original, study = map(read, (profile, previous, prior))
    sha = active['checkpoint_sha256']
    manifest = read(root / 'manifest.json')
    if (any(not row['complete'] or row['checkpoint_sha256'] != sha for row in (original, study))
            or study['source_sha256'] != file_hash(previous)
            or original['manifest_sha256'] != file_hash(root / 'manifest.json')):
        raise ValueError('Expected verified public sources and the preceding boundary test')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    cases = []
    for index, question, expected in QUESTIONS:
        old = original['cases'][index]
        name = old['case']
        parts = case_parts(root, name)
        outcomes = {}
        for label, handler in (('baseline', answer_current_or_quantity), ('candidate', answer_partial_public_item)):
            result = handler(runtime.open_chat(evidence_parts=parts), question)
            if expected in ('partial', 'answered'):
                grading = grade(parts, manifest, name, question, 'IQ', old['expected_words'], 'item_or_delivery',
                                {**result, 'status': 'answered'} if result['status'] == 'partial' else result)
                exact = result['status'] == expected and grading['exact']
                if expected == 'partial':
                    exact = (exact and result.get('reason') == 'commercial_evidence_required'
                             and 'fonte comercial' in result['answer'] and result['evidence'] == old['result']['evidence'])
            else:
                exact = (result['status'] in ('review', 'no_evidence') and not result.get('evidence')
                         and (expected == 'review' or result.get('reason') == expected))
            outcomes[label] = {'result': result, 'passed': exact}
        print(question, {key: row['passed'] for key, row in outcomes.items()}, flush=True)
        cases.append({'case': name, 'question': question, 'expected': expected, **outcomes})
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'prior_sha256': file_hash(prior),
              'candidate_sha256': file_hash(Path(__file__).with_name('kuma_public_contract_partial_experiment.py')),
              'cases': cases, 'passed': {label: sum(case[label]['passed'] for case in cases)
                                        for label in ('baseline', 'candidate')},
              'partial': sum(row['candidate']['result']['status'] == 'partial' for row in cases)}
    write_report(output, report)
    print(report['passed'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'prior', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

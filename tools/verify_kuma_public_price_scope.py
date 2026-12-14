"""Retest implied item references after changes of public-contract topic."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_price_followup_experiment import answer_public_price_followup
from tools.kuma_public_contract_price_scope_experiment import answer_price_scope
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources, grade


SEQUENCES = {
    'ufsm-equipment': (
        ('Que quantitativo foi publicado para o item 7?', 8, 'answered', 7),
        ('E o preço?', 8, 'commercial_evidence_required', 7),
        ('Qual é a vigência prevista para o contrato como um todo?', 5, 'review', None),
        ('E o preço?', 8, 'which_item', None),
        ('Qual é o quantitativo publicado para o item 6?', 9, 'answered', 6),
        ('Qual é o preço do item 7?', 8, 'commercial_evidence_required', 7),
        ('Qual o endereço para entregar os equipamentos e quanto tempo terei depois da nota de empenho?', 7, 'answered', None),
        ('E o preço desse item?', 8, 'which_item', None),
    ),
    'ufsm-laundry': (
        ('No cadastro, qual é o quantitativo e o preço publicados para o item 1?', 18, 'partial', 1),
        ('Qual prazo de pagamento está escrito na minuta da lavanderia?', 14, 'answered', None),
        ('E o valor unitário?', 18, 'which_item', None),
        ('Qual o preço do item 1?', 18, 'commercial_evidence_required', 1),
        ('A vigência do contrato de lavanderia ainda está em vigor hoje?', 13, 'execution_evidence_required', None),
        ('E o preço?', 18, 'which_item', None),
    ),
    'jfrj-maintenance': (
        ('Qual é o quantitativo e qual a unidade de medida do item 1 conforme a relação publicada?', 24, 'answered', 1),
        ('Depois do recebimento provisório, qual é o prazo do ateste definitivo na manutenção?', 22, 'answered', None),
        ('E o preço?', 24, 'which_item', None),
    ),
}


def run(profile, root, previous, source, output):
    active, original, prior = map(read, (profile, previous, source))
    sha = active['checkpoint_sha256']
    tool = Path(__file__).with_name('kuma_public_contract_price_followup_experiment.py')
    if (any(not row['complete'] or row['checkpoint_sha256'] != sha for row in (original, prior))
            or prior['candidate_sha256'] != file_hash(tool) or prior['promoted'] or not prior['public_sources']):
        raise ValueError('Expected the verified price conversation prototype')
    manifest = read(root / 'manifest.json')
    if original['manifest_sha256'] != file_hash(root / 'manifest.json'):
        raise ValueError('The public source manifest does not match the reproducible evaluation')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    sequences = {}
    for name, steps in SEQUENCES.items():
        parts = case_parts(root, name)
        conversations = {mode: runtime.open_chat(evidence_parts=parts) for mode in ('baseline', 'candidate')}
        rows = []
        for question, index, expected, item in steps:
            old = original['cases'][index]
            if old['case'] != name:
                raise ValueError('Reference case does not belong to this document')
            results = {}
            for mode, handler in (('baseline', answer_public_price_followup), ('candidate', answer_price_scope)):
                chat = conversations[mode]
                result = handler(chat, question)
                evidence = result.get('evidence') or {}
                actual = result['status'] if expected in ('answered', 'partial', 'review') else result.get('reason')
                exact = actual == expected and chat.last_item == item
                if expected in ('answered', 'partial'):
                    response = {**result, 'status': 'answered'} if result['status'] == 'partial' else result
                    judged = grade(parts, manifest, name, question, old['expected_route'], old['expected_words'], old['group'], response)
                    exact = exact and judged['exact'] and result['evidence'] == old['result']['evidence']
                elif expected == 'commercial_evidence_required':
                    exact = exact and not evidence and result.get('item') == item
                else:
                    exact = exact and not evidence
                results[mode] = {'result': result, 'item': chat.last_item, 'exact': exact}
            rows.append({'question': question, 'expected': expected, 'item': item, **results})
        sequences[name] = rows
        print(name, {mode: sum(row[mode]['exact'] for row in rows) for mode in ('baseline', 'candidate')}, flush=True)
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(source), 'original_sha256': file_hash(previous),
              'candidate_sha256': file_hash(tool.with_name('kuma_public_contract_price_scope_experiment.py')),
              'sequences': sequences, 'passed': {mode: sum(row[mode]['exact'] for rows in sequences.values() for row in rows)
                                                 for mode in ('baseline', 'candidate')}}
    write_report(output, report)
    print(report['passed'], flush=True)
    for rows in sequences.values():
        for row in rows:
            if not row['candidate']['exact']:
                print(row['question'], row['candidate']['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

"""Check price follow-ups, item changes, and isolation between public contracts."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_partial_experiment import answer_partial_public_item
from tools.kuma_public_contract_price_followup_experiment import answer_public_price_followup
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources


SESSIONS = {
    'ufsm-equipment': (
        ('No portal, qual é a quantidade e o preço previsto do item 7?', 'partial', 7),
        ('E o preço?', 'commercial_evidence_required', 7),
        ('E o preço do item 6?', 'commercial_evidence_required', 6),
        ('Qual é o quantitativo publicado para o item 6?', 'answered', 6),
        ('E o valor unitário desse item?', 'commercial_evidence_required', 6),
        ('E o preço do item 9999?', 'item_not_found', None),
        ('E o preço?', 'which_item', None),
    ),
    'ufsm-laundry': (
        ('E o preço?', 'which_item', None),
        ('Qual quantidade e preço constam no portal para o item 1?', 'partial', 1),
        ('E o valor total?', 'commercial_evidence_required', 1),
        ('O pagamento da lavanderia foi realizado na semana passada?', 'execution_evidence_required', 1),
    ),
    'school-food': (
        ('E o valor unitário?', 'which_item', None),
        ('No cadastro da licitação, quantas unidades aparecem para o item 1?', 'answered', 1),
        ('E o preço desse item?', 'commercial_evidence_required', 1),
    ),
}


def run(profile, root, previous, output):
    active, archive = map(read, (profile, previous))
    sha = active['checkpoint_sha256']
    source = Path(__file__).with_name('kuma_public_contract_partial_experiment.py')
    if (not archive['complete'] or not archive['public_sources'] or archive['promoted']
            or archive['checkpoint_sha256'] != sha or archive['candidate_sha256'] != file_hash(source)):
        raise ValueError('Expected the archived public partial-answer candidate')
    manifest = read(root / 'manifest.json')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    sessions = {}
    for name, turns in SESSIONS.items():
        parts = case_parts(root, name)
        states = {method: runtime.open_chat(evidence_parts=parts) for method in ('baseline', 'candidate')}
        cases = []
        for question, expected, item in turns:
            outcomes = {}
            for method, respond in (('baseline', answer_partial_public_item), ('candidate', answer_public_price_followup)):
                chat = states[method]
                response = respond(chat, question)
                actual = response['status'] if expected in ('partial', 'answered') else response.get('reason')
                evidence = response.get('evidence') or {}
                exact = actual == expected and chat.last_item == item
                if expected == 'commercial_evidence_required':
                    exact = exact and response.get('item') == item and not evidence and f'item {item}' in response['answer']
                elif expected in ('partial', 'answered'):
                    exact = exact and {'quantity', 'unit'} <= evidence.keys() and f'item {item}' in evidence['quantity']['ref'].casefold()
                else:
                    exact = exact and not evidence
                outcomes[method] = {'response': response, 'item': chat.last_item, 'passed': exact}
            cases.append({'question': question, 'expected': expected, 'item': item, **outcomes})
        sessions[name] = cases
        print(name, {arm: sum(row[arm]['passed'] for row in cases) for arm in ('baseline', 'candidate')}, flush=True)
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous),
              'candidate_sha256': file_hash(source.with_name('kuma_public_contract_price_followup_experiment.py')),
              'sessions': sessions, 'passed': {arm: sum(row[arm]['passed'] for cases in sessions.values() for row in cases)
                                               for arm in ('baseline', 'candidate')}}
    write_report(output, report)
    print(report['passed'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

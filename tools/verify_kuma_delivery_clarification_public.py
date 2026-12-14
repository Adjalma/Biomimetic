"""Use the active checkpoint when a delivery clarification returns to the contract."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_delivery_scope_experiment import answer_delivery_scope
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_delivery_clarification_turns import resume
from tools.verify_kuma_public_contracts import check_sources


CASES = (
    ('equipment_planned', 7, 'Em qual endereço entrego os equipamentos e qual o prazo a partir do empenho?',
     'O previsto.', 'cited_delivery'),
    ('equipment_actual', 7, 'Em qual endereço chegaram os equipamentos e quanto tempo demorou a entrega?',
     'A execução real.', 'execution_evidence_required'),
    ('laundry_planned', 19, 'Em qual endereço acontece a entrega das peças e qual o prazo contratual?',
     'O que o contrato prevê.', 'evidence_missing'),
    ('laundry_actual', 19, 'Em qual endereço chegaram as peças e quanto tempo demorou a entrega?',
     'O que aconteceu de fato.', 'execution_evidence_required'),
    ('equipment_ambiguous', 7, 'Em qual endereço entrego os equipamentos e qual o prazo a partir do empenho?',
     'Sim.', 'need_execution_clarification'),
    ('equipment_changed_source', 7, 'Em qual endereço entrego os equipamentos e qual o prazo a partir do empenho?',
     'O previsto.', 'gps_snapshot_mismatch'),
)


def run(profile, public, source, previous, output):
    active, manifest, archive, prior = read(profile), read(public / 'manifest.json'), read(source), read(previous)
    if (any(not report['complete'] or report['checkpoint_sha256'] != active['checkpoint_sha256']
            for report in (archive, prior)) or not prior['simulated'] or prior['promoted']
            or prior['public_sha256'] != file_hash(source) or archive['manifest_sha256'] != file_hash(public / 'manifest.json')):
        raise ValueError('Expected the archived benchmark and simulated clarification')
    check_sources(public, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    cases = []
    for name, index, question, reply, expected in CASES:
        reference = archive['cases'][index]
        scope = (reference['case'], archive['manifest_sha256'])
        observed_scope = (scope[0], 'changed') if expected == 'gps_snapshot_mismatch' else scope
        requests = []

        def lookup(original, selected):
            requests.append({'question': original, 'source': selected})
            parts = case_parts(public, selected[0])
            return answer_delivery_scope(runtime.open_chat(evidence_parts=parts), original)

        response, pending = resume({'question': question, 'source': scope}, reply, observed_scope, lookup)
        should_read = expected in ('cited_delivery', 'evidence_missing')
        if expected == 'cited_delivery':
            correct = (response['status'] == 'answered' and response.get('route') == reference['result']['route']
                       and response.get('evidence') == reference['result']['evidence'])
        else:
            correct = response['status'] == 'review' and response.get('reason') == expected and not response.get('evidence')
        row = {'name': name, 'question': question, 'reply': reply, 'expected': expected, 'result': response,
               'lookup': requests, 'pending': pending is not None,
               'pass': correct and len(requests) == int(should_read)
               and all(call['question'] == question and call['source'] == scope for call in requests)
               and (pending is not None) == (expected == 'need_execution_clarification')}
        cases.append(row)
        print(name, row['pass'], response.get('reason') or response['status'], flush=True)
    write_report(output, {'complete': True, 'promoted': False, 'public_sources': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
                          'public_sha256': file_hash(source), 'passed': sum(row['pass'] for row in cases),
                          'total': len(cases), 'model_lookups': sum(len(row['lookup']) for row in cases), 'cases': cases})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'public', 'source', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

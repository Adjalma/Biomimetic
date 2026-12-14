"""Trace which public contract questions call the neural intent classifier."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_intent import explicit_clause_or_scope_guard
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources


def run(profile, public, source, output):
    active, archive = map(read, (profile, source))
    manifest = read(public / 'manifest.json')
    if (not archive['complete'] or archive['checkpoint_sha256'] != active['checkpoint_sha256']
            or archive['manifest_sha256'] != file_hash(public / 'manifest.json')):
        raise ValueError('Expected the archived public contract evaluation')
    check_sources(public, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    rows = []
    for known in archive['cases']:
        question = known['question']
        chat = runtime.open_chat(evidence_parts=case_parts(public, known['case']))
        calls = []
        classify = chat._classify

        def trace(text):
            routed = classify(text)
            route, clause_route, corrected, confident = routed
            calls.append({'route': route, 'clause_route': clause_route, 'corrected': bool(corrected),
                          'confident': bool(confident)})
            return routed

        chat._classify = trace
        result = chat.answer(question)
        source_of_intent = ('neural_classifier' if calls else
                            'execution_rule' if result.get('reason') == 'execution_evidence_required' and asks_execution_status(question) else
                            'explicit_route' if explicit_clause_or_scope_guard(question) and result.get('route') else
                            'other_rule')
        rows.append({'case': known['case'], 'question': question, 'decision': source_of_intent, 'classifier_calls': calls,
                     'result': result, 'same': result == known['result']})
        print(source_of_intent, rows[-1]['same'], question, flush=True)
    counts = {kind: {'cases': sum(row['decision'] == kind for row in rows),
                     'answered': sum(row['decision'] == kind and row['result']['status'] == 'answered' for row in rows)}
              for kind in ('neural_classifier', 'execution_rule', 'explicit_route', 'other_rule')}
    write_report(output, {'complete': True, 'public_sources': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'counts': counts, 'same': sum(row['same'] for row in rows), 'cases': rows})
    print(counts, 'same:', sum(row['same'] for row in rows), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'public', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

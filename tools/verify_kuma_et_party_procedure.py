"""Verify named party evidence and external procedure questions in the pilot."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_et_passage_meta import fictional_et
from tools.benchmark_kuma_et_replay import MAPS, MAP_QUERIES
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import replication_fixture


def run(profile, output):
    settings = read(profile)
    runtime = UnifiedKuma.from_profile(profile, settings)
    conversation = runtime.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route
    maps = fictional_et('mapas', MAPS)
    matrices = replication_fixture()
    cases = [
        (maps, MAP_QUERIES[12][1], '13'),
        (maps, MAP_QUERIES[-2][1], 'uncertain_question'),
        (maps, 'O que a prestadora precisa proteger durante o manuseio?', '12'),
        (maps, 'Quais são as responsabilidades da tomadora no manuseio?', '13'),
        (maps, 'Onde posso apresentar recurso administrativo sobre a subcontratação?', 'uncertain_question'),
        (maps, 'Quais obrigações cabem à contratante e à contratada?', 'ambiguous_question_scope'),
        (maps, 'O contratante já liberou a sala na prática?', 'execution_evidence_required'),
        (maps, 'A ET permite subcontratação?', '10'),
        (maps, 'Qual é o local de execução da ET?', '5'),
        (maps, 'Qual é o prazo de execução da ET?', '9'),
        (matrices, 'O que a fornecedora precisa entregar segundo a ET?', '12'),
        (matrices, 'Quais obrigações o contratante assume na especificação técnica?', '13'),
        (matrices, 'Onde devo encaminhar contestação sobre a terceirização?', 'uncertain_question'),
        (matrices, 'Quais documentos de referência esta ET informa?', '3'),
    ]
    items = []
    for doc, question, expected in cases:
        source = doc['id'] + '.json'
        fingerprint = gps_document_sha256(doc)
        result = GpsPilot(conversation, lambda _: (doc, source)).answer(
            doc['id'], doc['updated_at'], question, expected_document_sha256=fingerprint)
        evidence = result.get('evidence', {})
        if expected.isdigit():
            section, = [row for row in doc['content']['sections'] if row['number'] == expected]
            passed = result['status'] == 'answered' and bool(evidence) and all(
                span['ref'] == expected and span['quote'] in section['content'] and span['source'] == source
                for span in evidence.values())
        else:
            passed = result['status'] == 'review' and result.get('reason') == expected and not evidence
            if expected == 'uncertain_question':
                passed = passed and 'edital' in result['answer'] and 'procedimento' in result['answer']
        passed = passed and result.get('document', {}).get('document_sha256') == fingerprint
        items.append({'document': doc['id'], 'question': question, 'expected': expected, 'passed': passed, 'result': result})
    passed = sum(row['passed'] for row in items)
    write_report(output, {'checkpoint_sha256': settings['checkpoint_sha256'], 'passed': passed, 'cases': items,
                          'complete': passed == len(items)})
    print(f'ET parties and procedures: {passed}/{len(items)}', flush=True)
    return passed == len(items)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    torch.set_num_threads(2)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)

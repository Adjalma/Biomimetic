"""Evaluate explicit choice of one revision-bound measurement report in the lab."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.contract_conversation import review_response
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_measured_quantity import QUESTION, MEASUREMENT_QUESTIONS, answer_measurement
from tools.verify_kuma_mixed_session import revision


BOLETIM_QUERY = re.compile(r'(?P<question>.+?)\s+(?:no|segundo o) boletim (?P<reference>[A-Z]+(?:-[A-Z0-9]+)+)\??', re.I)
REFERENCE = re.compile(r'[A-Z]+(?:-[A-Z0-9]+)+', re.ASCII)


def select_measurement(lookup, request, catalog):
    """Select a pinned catalog entry by exact reference for a measurement question."""
    question = request.get('question', '')
    if not isinstance(question, str) or len(question.encode()) > 512:
        return answer_measurement(lookup, request, natural=True)
    normalized = ' '.join(question.split())
    selected = BOLETIM_QUERY.fullmatch(normalized)
    body = selected['question'] if selected else normalized
    if not any(pattern.fullmatch(body.rstrip('?') + '?') for pattern in (QUESTION, *MEASUREMENT_QUESTIONS)):
        return answer_measurement(lookup, request, natural=True)
    if selected is None:
        return {'status': 'review', 'reason': 'measurement_reference_required',
                'answer': 'Qual boletim de medição devo consultar para esse item?'}
    reference = selected['reference'].upper()
    if not REFERENCE.fullmatch(reference):
        return review_response('gps_invalid_request')
    matches = [(record, pin) for record, pin in catalog if record['reference'].upper() == reference
               and record['et'] == request.get('et')]
    if len(matches) != 1:
        return {'status': 'review', 'reason': 'measurement_reference_ambiguous' if matches else 'measurement_reference_unknown',
                'answer': ('Há mais de uma versão para essa referência. Indique a revisão do boletim.' if matches
                           else 'Não encontrei esse boletim para a revisão selecionada da ET. Confira a referência.')}
    (record, pin), = matches
    return answer_measurement(lookup, {**request, 'question': body.rstrip('?') + '?'}, record,
                              record_version=pin, natural=True)


def run(profile, source, output):
    active, previous = read(profile), read(source)
    if (not previous['complete'] or previous['promoted'] or not previous['fictional']
            or previous['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified measurement wording report')
    et, ppu, _ = fixture('linha', SERVICES[2])
    docs = {doc['id']: doc for doc in (et, ppu)}

    def lookup(identifier):
        return docs[identifier], identifier + '.json'

    base = {'item': ITEM, 'et': revision(et), 'ppu': revision(ppu)}

    def entry(reference, quantity, *, scope=base['et'], status='confirmed', row=ITEM):
        record = {'id': f'medicao-{reference.lower()}', 'reference': reference, 'kind': 'measurement',
                  'status': status, 'et': scope, 'updated_at': '2026-12-13T20:29:00Z',
                  'items': [{'item': row, 'quantity': quantity, 'unit': 'lote'}]}
        return record, {'id': record['id'], 'updated_at': record['updated_at'], 'document_sha256': gps_document_sha256(record)}

    first, second = entry('BM-FICTICIO-51', 2), entry('BM-FICTICIO-52', 3)
    old = entry('BM-FICTICIO-53', 9, scope={**base['et'], 'document_sha256': '0' * 64})
    pending = entry('BM-FICTICIO-54', 7, status='draft')
    neighbor = entry('BM-FICTICIO-55', 6, row='2.05')
    duplicate = entry('BM-FICTICIO-51', 8)
    tampered = ({**first[0], 'items': [{'item': ITEM, 'quantity': 11, 'unit': 'lote'}]}, first[1])
    catalog = (first, second, old, pending, neighbor)
    cases = []
    for name, question, available, expected, quantity in (
        ('first', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-51?', catalog, 'BM-FICTICIO-51', 2),
        ('second', 'Quanto mediram no item 2.04 segundo o boletim bm-ficticio-52?', catalog, 'BM-FICTICIO-52', 3),
        ('unspecified', 'Quanto foi medido no item 2.04?', catalog, 'measurement_reference_required', None),
        ('unknown', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-99?', catalog, 'measurement_reference_unknown', None),
        ('other_revision', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-53?', catalog, 'measurement_reference_unknown', None),
        ('ambiguous', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-51?', (*catalog, duplicate),
         'measurement_reference_ambiguous', None),
        ('tampered', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-51?', (tampered, second), 'execution_evidence_required', None),
        ('pending', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-54?', catalog, 'execution_evidence_required', None),
        ('neighbor', 'Quanto foi medido no item 2.04 no boletim BM-FICTICIO-55?', catalog, 'execution_evidence_required', None),
        ('commercial', 'Qual o valor da fatura do item 2.04 no boletim BM-FICTICIO-51?', catalog,
         'gps_commercial_evidence_required', None),
        ('planned', 'Qual quantidade a ET prevê para o item 2.04?', catalog, 'planned', None),
    ):
        response = select_measurement(lookup, {**base, 'question': question}, available)
        evidence = response.get('evidence', {}).get('measurement')
        if quantity is not None:
            pinned = first[1] if quantity == 2 else second[1]
            exact = (response['status'] == 'answered' and evidence and evidence['reference'] == expected
                     and evidence['quantity'] == quantity and evidence['document_sha256'] == pinned['document_sha256'])
        elif expected == 'planned':
            exact = response['status'] == 'answered' and response['evidence']['et']['quantity']['text'] == '5' and not evidence
        else:
            exact = response.get('reason') == expected and not evidence
        cases.append({'name': name, 'question': question, 'expected': expected, 'response': response, 'exact': bool(exact)})
    report = {'complete': all(row['exact'] for row in cases), 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'cases': cases, 'passed': sum(row['exact'] for row in cases)}
    write_report(output, report)
    print(f"Measurement selection: {report['passed']}/{len(cases)}", flush=True)
    if not report['complete']:
        print([(row['name'], row['response'].get('reason')) for row in cases if not row['exact']], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

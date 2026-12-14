"""Check a local response based on an explicitly selected fictional measurement record."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re

from kuma_native.contract_conversation import review_response
from kuma_native.contract_intent import requests_commercial_value
from kuma_native.gps_contract import _key, confirmed_gps_unit, et_activity_items, gps_document_sha256, select_gps_snapshot
from kuma_native.long_training import file_hash
from kuma_native.verified_quantities import quantity_label, read_quantity
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


QUESTION = re.compile(r'Qual foi a quantidade medida no item (?P<item>[0-9]+(?:\.[0-9]+)*)\?', re.I)
ITEM_REF = r'(?P<item>[0-9]+(?:\.[0-9]+)*)'
PAST_MEASUREMENT_COST = re.compile(r'\bquanto custou (?:a medição|o boletim de medição)\b', re.I)
MEASUREMENT_QUESTIONS = tuple(re.compile(pattern, re.I) for pattern in (
    rf'Quanto (?:já )?(?:foi medido|mediram|ficou medido) (?:no|do|para o) item {ITEM_REF}\??',
    rf'Quant[oa]s [a-zà-ü0-9²³]+ (?:já )?(?:foram medid[oa]s|passaram na medição) (?:no|do) item {ITEM_REF}\??',
    rf'Qual (?:é a|a|foi a) quantidade (?:já )?medida (?:no|do) item {ITEM_REF}\??',
    rf'(?:No|Para o) item {ITEM_REF},? quant[oa] (?:já )?(?:foi medido|mediram|consta no boletim de medição)\??',
))


def answer_measurement(lookup, request, record=None, *, record_version=None, natural=False):
    """Quote the selected measurement and keep ordinary contract quantities on their existing path."""
    question = request.get('question', '')
    if not isinstance(question, str) or len(question.encode()) > 512:
        return pair_quantity(lookup, request)
    match = QUESTION.fullmatch(question.strip())
    if natural and not match:
        normalized = ' '.join(question.split())
        match = next((candidate for pattern in MEASUREMENT_QUESTIONS if (candidate := pattern.fullmatch(normalized))), None)
    if natural and (requests_commercial_value(question) or PAST_MEASUREMENT_COST.search(question)):
        return review_response('gps_commercial_evidence_required')
    if natural and match and record is None:
        return review_response('execution_evidence_required')
    if not (match and record is not None):
        return pair_quantity(lookup, request)
    item = _key(match['item'])
    if item != _key(request.get('item')) or 'items' in request:
        return review_response('gps_invalid_request')
    if not isinstance(record, dict) or not isinstance(record_version, dict):
        return review_response('execution_evidence_required')
    et_version = request.get('et')
    if not isinstance(et_version, dict):
        return review_response('gps_invalid_request')
    expected_digest = et_version.get('document_sha256')
    if (not expected_digest or record.get('et') != et_version
            or record.get('kind') != 'measurement' or record.get('status') != 'confirmed'
            or not all(isinstance(record.get(key), str) and record[key].strip() for key in ('id', 'updated_at', 'reference'))
            or record_version.get('id') != record['id'] or record_version.get('updated_at') != record['updated_at']
            or record_version.get('document_sha256') != gps_document_sha256(record)
            or not isinstance(record.get('items'), list)):
        return review_response('execution_evidence_required')
    try:
        if not isinstance(et_version.get('document_id'), str) or not et_version['document_id']:
            return review_response('gps_invalid_request')
        et, filename = lookup(et_version['document_id'])
        document, snapshot = select_gps_snapshot(
            et, expected_id=et_version['document_id'], expected_updated_at=et_version.get('updated_at'),
            expected_document_sha256=expected_digest, source=filename,
        )
        scope = et_activity_items(document['content'], filename).get(item)
    except (KeyError, OSError, ValueError):
        return review_response('execution_evidence_required')
    if document['document_type'] not in ('ET', 'especificacao_tecnica') or not scope:
        return review_response('execution_evidence_required')
    if not all(isinstance(row, dict) for row in record['items']):
        return review_response('execution_evidence_required')
    rows = [row for row in record['items'] if _key(row.get('item')) == item]
    if len(rows) != 1:
        return review_response('execution_evidence_required')
    row, = rows
    amount = read_quantity(row.get('quantity'))
    unit = confirmed_gps_unit(row.get('unit'))
    if amount.value is None or amount.value.adjusted() > 25 or amount.value.adjusted() < -25 or not unit or unit != scope['unit'].text:
        return review_response('execution_evidence_required')
    measured = quantity_label(amount.value, unit)
    return {'status': 'answered', 'item': item, 'answer': f'O registro {record["reference"]} informa {measured} medidos no item {item}.',
            'evidence': {'et': snapshot,
                         'measurement': {**{key: record_version[key] for key in ('id', 'updated_at', 'document_sha256')},
                                         'reference': record['reference'], 'item': item, 'quantity': row['quantity'], 'unit': unit}}}


def run(profile, previous, output):
    active, prior = read(profile), read(previous)
    if (not prior['complete'] or prior['promoted'] or not prior['fictional']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the completed execution question experiment')
    et, ppu, expected = fixture('subsecao', SERVICES[2])
    documents = {doc['id']: doc for doc in (et, ppu)}

    def lookup(identifier):
        return documents[identifier], identifier + '.json'

    expected_measurement = {'item': ITEM, 'quantity': '2,5', 'unit': 'lote'}
    record = {'kind': 'measurement', 'status': 'confirmed', 'id': 'medicao-ficticia-37',
              'reference': 'BM-FICTICIO-37', 'updated_at': '2026-12-13T20:25:00Z', 'et': revision(et),
              'items': [expected_measurement, {'item': '2.05', 'quantity': 7, 'unit': 'lote'}]}
    question = f'Qual foi a quantidade medida no item {ITEM}?'
    base = {'item': ITEM, 'et': revision(et), 'ppu': revision(ppu), 'question': question}

    def version(payload):
        return {**revision(payload), 'id': payload['id']}

    def ask(payload=record, *, selected=None, request=base):
        return answer_measurement(lookup, request, payload, record_version=selected or version(payload))

    def replace_item(**fields):
        return {**record, 'items': [{**expected_measurement, **fields}]}

    valid = ask()
    zero = ask(replace_item(quantity='0'))
    plan = {**base, 'question': f'Qual quantidade a ET prevê para o item {ITEM}?'}
    actual_non_measurement = {**base, 'question': f'O item {ITEM} foi executado?'}
    cases = {'valid': valid, 'zero': zero, 'planned': ask(request=plan), 'no_record': answer_measurement(lookup, base),
             'pending': ask({**record, 'status': 'draft'}), 'wrong_et': ask({**record, 'et': revision(ppu)}),
             'same_time_modified_record': ask(replace_item(quantity='9'), selected=version(record)),
             'wrong_item': ask(replace_item(item='2.05')), 'unit_conflict': ask(replace_item(unit='metro')),
             'ambiguous_amount': ask(replace_item(quantity='2.500')), 'missing_amount': ask(replace_item(quantity=None)),
             'duplicate': ask({**record, 'items': [expected_measurement, expected_measurement]}),
             'request_mismatch': ask(request={**base, 'item': '2.05'}), 'execution_status': ask(request=actual_non_measurement)}
    invalid = set(cases) - {'valid', 'zero', 'planned', 'request_mismatch'}
    checks = {name: cases[name].get('reason') == 'execution_evidence_required' and 'evidence' not in cases[name]
              for name in sorted(invalid)}
    checks.update(valid=valid['status'] == 'answered' and '2,5 lotes' in valid['answer'] and '7 lotes' not in valid['answer']
                  and record['reference'] in valid['answer'] and valid['evidence']['et']['document_sha256'] == gps_document_sha256(et)
                  and valid['evidence']['measurement']['document_sha256'] == gps_document_sha256(record),
                  zero=zero['status'] == 'answered' and '0 lotes' in zero['answer'],
                  planned=cases['planned'] == pair_quantity(lookup, plan)
                  and cases['planned']['evidence']['et']['quantity']['text'] == expected['et_quantity'],
                  request_mismatch=cases['request_mismatch'].get('reason') == 'gps_invalid_request')
    report = {'complete': all(checks.values()), 'promoted': False, 'fictional': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'record': deepcopy(record), 'cases': cases, 'checks': checks, 'passed': sum(checks.values())}
    write_report(output, report)
    print(f"Measurement records: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
        raise SystemExit(1)


def run_language(profile, previous, output):
    active, prior = read(profile), read(previous)
    if (not prior['complete'] or prior['promoted'] or not prior['fictional']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified measurement report')
    et, ppu, _ = fixture('reordenada', SERVICES[2])
    docs = {doc['id']: doc for doc in (et, ppu)}

    def lookup(identifier):
        return docs[identifier], identifier + '.json'

    base = {'item': ITEM, 'et': revision(et), 'ppu': revision(ppu)}
    record = {**prior['record'], 'id': 'medicao-ficticia-42', 'reference': 'BM-FICTICIO-42',
              'et': base['et'], 'items': [{'item': ITEM, 'quantity': 3, 'unit': 'lote'}]}
    version = {'id': record['id'], 'updated_at': record['updated_at'], 'document_sha256': gps_document_sha256(record)}
    scenarios = {
        'measured': ('Quanto foi medido no item 2.04?', 'Quanto mediram do item 2.04?',
                     'Quanto já foi medido para o item 2.04?', 'Quantos lotes foram medidos no item 2.04?',
                     'Quantos lotes passaram na medição do item 2.04?', 'Qual a quantidade já medida do item 2.04?',
                     'No item 2.04, quanto mediram?', 'Para o item 2.04, quanto consta no boletim de medição?'),
        'planned': ('Quanto a ET prevê para o item 2.04?', 'Qual é a quantidade prevista do item 2.04?',
                    'Quantos lotes devem ser medidos no item 2.04?', 'Quanto a PPU propõe para o item 2.04?'),
        'other_event': ('Quantos lotes já foram entregues no item 2.04?', 'O item 2.04 foi executado?',
                        'O fiscal já aprovou o aceite do item 2.04?', 'Em que data o item 2.04 foi medido?'),
        'commercial': ('Qual o valor da fatura do item 2.04?', 'Qual é o preço unitário do item 2.04?',
                       'Quanto custou a medição do item 2.04?'),
    }
    rows = []
    planned = pair_quantity(lookup, base)
    expected_reasons = {'other_event': 'execution_evidence_required', 'commercial': 'gps_commercial_evidence_required'}
    for group, questions in scenarios.items():
        for question in questions:
            request = {**base, 'question': question}
            before = answer_measurement(lookup, request, record, record_version=version)
            after = answer_measurement(lookup, request, record, record_version=version, natural=True)

            def exact(response):
                if group == 'measured':
                    return (response['status'] == 'answered' and '3 lotes' in response['answer']
                            and response.get('evidence', {}).get('measurement', {}).get('document_sha256') == version['document_sha256'])
                if group == 'planned':
                    return response == planned
                return response.get('reason') == expected_reasons[group] and 'measurement' not in response.get('evidence', {})

            rows.append({'question': question, 'group': group, 'before': before, 'after': after,
                         'before_exact': exact(before), 'after_exact': exact(after)})
    checks = {}
    for name, question, options, request in (
        ('missing', scenarios['measured'][-1], {}, base),
        ('missing_item', scenarios['measured'][0], {'record': record, 'record_version': version}, {**base, 'item': '2.05'}),
        ('stale', scenarios['measured'][0], {'record': {**record, 'reference': 'BM-ALTERADO'}, 'record_version': version}, base),
    ):
        reply = answer_measurement(lookup, {**request, 'question': question}, natural=True, **options)
        checks[name] = (reply.get('reason') == ('gps_invalid_request' if name == 'missing_item' else 'execution_evidence_required')
                        and 'evidence' not in reply)
    report = {'complete': True, 'fictional': True, 'promoted': False, 'source_sha256': file_hash(previous),
              'checkpoint_sha256': active['checkpoint_sha256'], 'cases': rows, 'checks': checks,
              'before': sum(row['before_exact'] for row in rows), 'after': sum(row['after_exact'] for row in rows)}
    write_report(output, report)
    print(f"Measurement language: {report['before']} -> {report['after']}/{len(rows)}. Guards {sum(checks.values())}/{len(checks)}.",
          flush=True)
    for row in rows:
        if not row['after_exact']:
            print(row['group'], row['question'], row['after'].get('reason'), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for arg in ('profile', 'previous', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--language', action='store_true')
    args = parser.parse_args()
    verify = run_language if args.language else run
    verify(args.profile, args.previous, args.output)

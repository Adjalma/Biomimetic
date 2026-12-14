"""Test a brief measurement clarification scoped to the current document selection."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_measurement_selection import REFERENCE, select_measurement
from tools.verify_kuma_mixed_session import revision


SHORT_REFERENCE = re.compile(r'(?:boletim\s+)?(?P<reference>' + REFERENCE.pattern + r')[.!?]?', re.I | re.ASCII)


def reply(state, lookup, request, catalog):
    """Use one pending measurement question only within its original selection."""
    question = request.get('question', '')
    short = SHORT_REFERENCE.fullmatch(question.strip()) if isinstance(question, str) else None
    pending = state.get('measurement')
    scope = {key: request.get(key) for key in ('item', 'items', 'et', 'ppu')}
    if short:
        if pending is None or pending['scope'] != scope:
            state.pop('measurement', None)
            return {'status': 'review', 'reason': 'measurement_question_required',
                    'answer': 'Qual item e qual medição você quer consultar nesse boletim?'}
        original = pending['question'].rstrip().rstrip('?')
        result = select_measurement(lookup, {**request, 'question': f'{original} no boletim {short["reference"]}?'}, catalog)
        if result.get('reason') != 'measurement_reference_unknown':
            state.pop('measurement', None)
        return result
    state.pop('measurement', None)
    result = select_measurement(lookup, request, catalog)
    if result.get('reason') == 'measurement_reference_required':
        state['measurement'] = {'scope': deepcopy(scope), 'question': question}
    return result


def run(profile, source, output):
    active, prior = read(profile), read(source)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified measurement catalog report')
    et, ppu, _ = fixture('subsecao', SERVICES[2])
    docs = {doc['id']: doc for doc in (et, ppu)}

    def lookup(identifier):
        return docs[identifier], identifier + '.json'

    base = {'item': ITEM, 'et': revision(et), 'ppu': revision(ppu)}
    record = {'id': 'medicao-ficticia-61', 'reference': 'BM-FICTICIO-61', 'kind': 'measurement',
              'status': 'confirmed', 'et': base['et'], 'updated_at': '2026-12-13T20:31:00Z',
              'items': [{'item': ITEM, 'quantity': 4, 'unit': 'lote'}]}
    pin = {'id': record['id'], 'updated_at': record['updated_at'], 'document_sha256': gps_document_sha256(record)}
    catalog = [(record, pin)]
    state, exchanges = {}, {}
    open_question = 'Quanto foi medido no item 2.04?'

    def say(name, message, *, scope=base, session=state, available=catalog):
        result = reply(session, lookup, {**scope, 'question': message}, available)
        exchanges[name] = {'question': message, 'response': result, 'pending': 'measurement' in session}
        return result

    say('reference_without_question', 'BM-FICTICIO-61')
    say('ask_for_reference', open_question)
    say('unknown_reference', 'BM-FICTICIO-99')
    answered = say('corrected_reference', 'Boletim bm-ficticio-61.')
    say('consumed', 'BM-FICTICIO-61')
    say('open_for_other_session', open_question)
    say('isolated_session', 'BM-FICTICIO-61', session={})
    say('changed_item', 'BM-FICTICIO-61', scope={**base, 'item': '2.05'})
    say('open_for_other_revision', open_question)
    say('changed_revision', 'BM-FICTICIO-61', scope={**base, 'et': {**base['et'], 'document_sha256': '0' * 64}})
    say('open_for_new_topic', open_question)
    planned = say('new_topic', 'Qual quantidade a ET prevê para o item 2.04?')
    say('after_new_topic', 'BM-FICTICIO-61')
    say('open_for_modified_record', open_question)
    say('modified_record', 'BM-FICTICIO-61', available=[({**record, 'items': [{'item': ITEM, 'quantity': 9, 'unit': 'lote'}]}, pin)])
    measurement = answered.get('evidence', {}).get('measurement', {})
    checks = {
        'ask_for_reference': exchanges['ask_for_reference']['response'].get('reason') == 'measurement_reference_required'
        and exchanges['ask_for_reference']['pending'],
        'unknown_can_retry': exchanges['unknown_reference']['response'].get('reason') == 'measurement_reference_unknown'
        and exchanges['unknown_reference']['pending'],
        'selected_reference_keeps_original_scope': answered['status'] == 'answered' and answered['item'] == ITEM
        and measurement.get('quantity') == 4 and measurement.get('document_sha256') == pin['document_sha256']
        and answered['evidence']['et']['document_sha256'] == base['et']['document_sha256'],
        'selection_consumes_context': not exchanges['corrected_reference']['pending'],
        'new_topic_keeps_planned_answer': planned['status'] == 'answered' and not exchanges['new_topic']['pending']
        and planned['evidence']['et']['quantity']['text'] == '5',
        'modified_record_rejected': exchanges['modified_record']['response'].get('reason') == 'execution_evidence_required'
        and 'evidence' not in exchanges['modified_record']['response'],
    }
    for name in ('reference_without_question', 'consumed', 'isolated_session', 'changed_item', 'changed_revision', 'after_new_topic'):
        row = exchanges[name]
        checks[name] = row['response'].get('reason') == 'measurement_question_required' and not row['pending']
    report = {'complete': all(checks.values()), 'fictional': True, 'promoted': False,
              'source_sha256': file_hash(source), 'checkpoint_sha256': active['checkpoint_sha256'],
              'checks': checks, 'passed': sum(checks.values()), 'exchanges': exchanges}
    write_report(output, report)
    print(f"Measurement dialogue: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

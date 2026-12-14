"""Exercise a fictional GPS inspection record without accessing production."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.kuma_gps_chat_inspection_record_experiment import route_inspection_record
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve
from tools.verify_kuma_mixed_session import revision


def pin(payload):
    return {'id': payload['id'], 'updated_at': payload['updated_at'], 'document_sha256': gps_document_sha256(payload)}


def run(profile, journey, previous, output):
    active, original, prior = map(read, (profile, journey, previous))
    sha = active['checkpoint_sha256']
    if any(not report['complete'] or report['checkpoint_sha256'] != sha for report in (original, prior)):
        raise ValueError('Expected the verified GPS journey and occurrence test')
    document = deepcopy(original['et'])
    document['id'] = 'et-ficticia-vistoria-paineis'
    document['updated_at'] = '2026-12-12T09:00:00Z'
    document['content']['contract_number'] = 'FICTICIO-VISTORIA-PAINEIS'
    section = next(row for row in document['content']['sections'] if row['number'] == '6')
    section['content'] = 'Item 8.03: Serviço: vistoria de painéis; Unidade: unidade; Quantidade: 5'
    et = approve({'document': document, 'provenance': {'6': True}})
    selected = revision(et)
    event = {'kind': 'inspection', 'status': 'confirmed', 'id': 'reg-ficticio-vistoria-16',
             'reference': 'VT-FICTICIO-16', 'et': selected, 'item': '8.03',
             'updated_at': '2026-12-12T18:45:00Z', 'occurred_on': '2026-12-12', 'acceptance': 'pending'}
    question = 'Houve uma vistoria técnica no item 8.03?'
    acceptance = 'A vistoria do item 8.03 ocorreu com aceite?'
    recorded = 'execution_evidence_required'
    state = {'checklist': ['activities'], 'fields': {}}
    cases = []

    def ask(label, expected, *, message=question, register=event, record_version=None, current_et=et, scope=selected):
        initial = deepcopy(state)
        selected_record = pin(register) if record_version is None and register else record_version
        result = route_inspection_record(state, message, et=current_et, et_version=scope,
                                          record=register, record_version=selected_record)
        actual = result.get('reason', result['status'])
        evidence = result.get('evidence')
        exact = actual == expected and state == initial and 'draft' not in result
        if expected == 'answered':
            exact = (exact and evidence is not None and evidence['inspection']['item'] == '8.03'
                     and evidence['inspection']['document_sha256'] == selected_record['document_sha256']
                     and evidence['et']['document_sha256'] == scope['document_sha256']
                     and 'VT-FICTICIO-16' in result['answer'] and '12/12/2026' in result['answer']
                     and ('confirma o aceite' in result['answer']) == ('aceite' in message))
        else:
            exact = exact and evidence is None
        cases.append({'label': label, 'question': message, 'expected': expected, 'response': result,
                      'exact': exact, 'state_preserved': state == initial})

    ask('occurrence', 'answered')
    ask('acceptance_pending', 'inspection_acceptance_evidence_required', message=acceptance)
    ask('acceptance_confirmed', 'answered', message=acceptance, register={**event, 'acceptance': 'confirmed'})
    ask('no_record', recorded, register=None)
    ask('different_item', recorded, register={**event, 'item': '8.04'})
    ask('different_contract', recorded, register={**event, 'et': {**selected, 'document_id': 'et-ficticia-outra'}})
    ask('modified_record', recorded, register={**event, 'acceptance': 'confirmed'}, record_version=pin(event))
    ask('unconfirmed_record', recorded, register={**event, 'status': 'draft'})
    ask('ambiguous_item', 'inspection_item_required', message='Houve vistoria nos itens 8.03 e item 8.04?')
    ask('item_missing', 'inspection_item_required', message='Houve uma vistoria técnica?')
    ask('schedule', 'schedule_evidence_required', message='Havia uma vistoria prevista na ET?')
    ask('procedure', 'guidance', message='Como registro a inspeção do item 8.03?')
    ask('relative_period', 'inspection_period_requires_review', message='Houve vistoria ontem no item 8.03?')
    ask('explicit_period', 'inspection_period_requires_review', message='Houve vistoria no item 8.03 em 10/12/2026?')
    ask('impossible_record_date', recorded, register={**event, 'occurred_on': '2026-12-13'})
    updated = deepcopy(et)
    updated['updated_at'] = '2026-12-13T19:37:00Z'
    ask('old_record_for_new_revision', recorded, current_et=updated, scope=revision(updated))
    ask('payload_revision_mismatch', recorded, current_et=updated)
    ask('unapproved_et', recorded, current_et=document)
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': sha,
              'journey_sha256': file_hash(journey), 'source_sha256': file_hash(previous),
              'tool_sha256': file_hash(Path(__file__).with_name('kuma_gps_chat_inspection_record_experiment.py')),
              'scope': 'Explicit fixture record and selected ET. An external system supplies both trusted revisions.',
              'passed': sum(row['exact'] for row in cases), 'cases': cases}
    write_report(output, report)
    print(f"Inspection record: {report['passed']}/{len(cases)}", flush=True)
    for row in cases:
        if not row['exact']:
            print(row['label'], row['expected'], row['response'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))

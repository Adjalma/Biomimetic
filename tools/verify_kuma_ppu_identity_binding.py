"""Bind explicit identity evidence to the selected row in verified fictional exports."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import _key, et_activity_items, gps_ppu_rows, select_gps_snapshot
from kuma_native.gps_quantity_pair import _contract_number
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.benchmark_kuma_ppu_asset_location import request_for
from tools.benchmark_kuma_ppu_identity_text import REGISTERED, extract
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from kuma_native.long_training import file_hash


def from_service(text, registry):
    # Use explicitly delimited fields inside the already verified service span.
    return extract('\n'.join(part.strip() for part in text.split(' | ')), registry)


def selected_ppu_text(content, item):
    selected = []
    for row in gps_ppu_rows(content):
        keys = {_key(row[key]) for key in ('itemNumber', 'item_number') if key in row}
        if item not in keys:
            continue
        if len(keys) != 1:
            raise DocumentReview('gps_conflicting_fields')
        selected.append(row.get('description'))
    if len(selected) > 1:
        raise DocumentReview('gps_duplicate_item')
    if not selected:
        raise DocumentReview('item_not_found')
    return selected[0] if isinstance(selected[0], str) else ''


def compare(et, ppu, request, *, registry=REGISTERED, extractor=from_service):
    documents, exports = {}, {}
    try:
        item = _key(request['item'])
        if not item:
            raise DocumentReview('gps_invalid_request')
        for role, payload in (('et', et), ('ppu', ppu)):
            expected = request[role]
            if not expected.get('document_sha256'):
                raise DocumentReview('gps_invalid_request')
            exports[role], documents[role] = select_gps_snapshot(
                payload, expected_id=expected['id'], expected_updated_at=expected['updated_at'],
                expected_document_sha256=expected['document_sha256'], source=f'{role}.json', allow_proposal=role == 'ppu',
            )
        if exports['et']['document_type'] != 'ET' or exports['ppu']['document_type'] != 'PPU':
            raise DocumentReview('gps_invalid_document')
        contract = _contract_number(exports['et'])
        if not contract or contract != _contract_number(exports['ppu']):
            raise DocumentReview('gps_pair_contract_mismatch')
        item_scope = et_activity_items(exports['et']['content'], documents['et']['source']).get(item)
        if item_scope is None:
            raise DocumentReview('item_not_found')
        span = item_scope['service']
        ppu_text = selected_ppu_text(exports['ppu']['content'], item)
    except DocumentReview as error:
        return {'status': 'review', 'reason': str(error)}

    fields, issues = {}, {}
    for role, service, ref in (('et', span.text, span.ref), ('ppu', ppu_text, f'Item {item} / descrição')):
        found, blocked = extractor(service, registry)
        fields[role] = {field: {**evidence, 'ref': ref, 'source': documents[role]['source']}
                        for field, evidence in found.items()}
        issues[role] = blocked
    shared = set(fields['et']) & set(fields['ppu'])
    conflicts = sorted(field for field in shared if fields['et'][field]['identifier'] != fields['ppu'][field]['identifier'])
    status = 'review' if conflicts or any(issues.values()) else 'identities_match' if len(shared) == 2 else 'unverified'
    return {'status': status, 'item': item, 'documents': documents, 'evidence': fields, 'issues': issues,
            'conflicts': conflicts}


def run(profile, source, output):
    active, verified = map(read, (profile, source))
    if verified['checkpoint_sha256'] != active['checkpoint_sha256'] or verified['exact'] != len(verified['cases']):
        raise ValueError('Expected the validated text extraction prototype')
    service_text = 'Conferir o conjunto | Equipamento: BOMBA-NORTE-03 | Local de execução: OFICINA-01'
    neighbor = 'Conferir o outro conjunto | Equipamento: MOTOR-AREIA-02 | Local de execução: OFICINA-10'
    et, ppu, original = fixture('subsecao', SERVICES[0])
    target = next(row for row in et['content']['sections'] if row['number'] == original['scope_ref'])
    target['content'] = (f'Item {ITEM}: Serviço: {service_text}; Unidade: lote; Quantidade: 2\n'
                         f'Item 2.05: Serviço: {neighbor}; Unidade: lote; Quantidade: 3')
    ppu['content']['ppu_items'][0]['description'] = service_text
    ppu['content']['ppu_items'].append({'itemNumber': '2.05', 'description': neighbor})

    def alter(text):
        copy = deepcopy(ppu)
        copy['content']['ppu_items'][0]['description'] = text
        return copy

    def ask(after=ppu, *, before=et, expected=None, item=ITEM):
        return compare(before, after, expected or request_for(before, after, item=item))

    changed = alter(service_text.replace('BOMBA-NORTE-03', 'BOMBA-NORTE-030'))
    wrong_local = alter(service_text.replace('OFICINA-01', 'OFICINA-10'))
    duplicate = deepcopy(ppu)
    duplicate['content']['ppu_items'].append({'itemNumber': ITEM, 'description': neighbor})
    moved = deepcopy(et)
    next(row for row in moved['content']['sections'] if row['number'] == original['scope_ref'])['status'] = 'draft'
    other_contract = deepcopy(ppu)
    other_contract['content']['contract_number'] = 'FICTICIO-SEM-VINCULO'
    cases = {'same': ask(), 'other_asset': ask(changed), 'other_location': ask(wrong_local),
             'missing': ask(alter('Conferir o conjunto')), 'conflict': ask(alter(service_text + ' | Equipamento: MOTOR-AREIA-02')),
             'neighbor': ask(item='2.05'), 'stale': ask(changed, expected=request_for(et, ppu)),
             'draft_et_scope': ask(before=moved), 'other_contract': ask(other_contract),
             'duplicate': ask(duplicate), 'unknown_item': ask(item='9.99')}
    checks = {'same': cases['same']['status'] == 'identities_match'
              and cases['same']['evidence']['et']['asset']['ref'] == original['scope_ref'],
              'other_asset': cases['other_asset'].get('conflicts') == ['asset'],
              'other_location': cases['other_location'].get('conflicts') == ['location'],
              'missing': cases['missing']['status'] == 'unverified',
              'conflict': cases['conflict'].get('issues', {}).get('ppu') == {'asset': 'conflicting_identifiers'},
              'neighbor': cases['neighbor']['status'] == 'identities_match'
              and cases['neighbor']['evidence']['et']['asset']['identifier'] == 'MOTOR-AREIA-02',
              'stale': cases['stale'].get('reason') == 'gps_snapshot_mismatch',
              'draft_et_scope': cases['draft_et_scope'].get('reason') == 'item_not_found',
              'other_contract': cases['other_contract'].get('reason') == 'gps_pair_contract_mismatch',
              'duplicate': cases['duplicate'].get('reason') == 'gps_duplicate_item',
              'unknown_item': cases['unknown_item'].get('reason') == 'item_not_found'}
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': all(checks.values()), 'promoted': False, 'fictional': True,
              'checks': checks, 'cases': cases, 'passed': sum(checks.values())}
    write_report(output, report)
    print(f"Revision-bound text extraction: {report['passed']}/{len(checks)}", flush=True)
    for name, passed in checks.items():
        if not passed:
            print(name, cases[name], flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)

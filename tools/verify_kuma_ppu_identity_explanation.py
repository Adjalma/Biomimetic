"""Exercise an evidence-backed identity explanation beside the existing ET/PPU audit."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision
from tools.verify_kuma_ppu_identity_binding import compare
from tools.benchmark_kuma_ppu_asset_location import request_for


LABELS = {'asset': 'Equipamento', 'location': 'Local de execução'}


def explain(audit, comparison):
    if (audit.get('item') != comparison.get('item') or not audit.get('documents')
            or not comparison.get('documents') or audit.get('reason') == 'item_not_found'):
        return audit
    for role in ('et', 'ppu'):
        for key in ('id', 'updated_at', 'document_sha256'):
            left, right = audit['documents'][role].get(key), comparison['documents'][role].get(key)
            if not left or left != right:
                return audit
    codes = {row['code'] for row in audit.get('findings', [])}
    if codes & {'financial_field', 'financial_text'}:
        return audit
    conflicts = comparison.get('conflicts', [])
    if not conflicts:
        return audit
    evidence = {role: {field: comparison['evidence'][role][field] for field in conflicts} for role in ('et', 'ppu')}
    statements = []
    for field in conflicts:
        left, right = (evidence[role][field] for role in ('et', 'ppu'))
        statements.append(f'{LABELS[field]} diverge. A ET (seção {left["ref"]}) registra “{left["quote"]}”. '
                          f'A PPU (item {audit["item"]}) registra “{right["quote"]}”.')
    return {**audit, 'status': 'review', 'answer': ' '.join((audit['answer'], *statements)),
            'identity_evidence': evidence, 'identity_conflicts': conflicts}


def explain_items(audit, comparisons):
    if 'items' not in audit:
        return audit
    rows = [explain(row, comparisons[row['item']]) if row.get('item') in comparisons else row
            for row in audit['items']]
    if rows == audit['items']:
        return audit
    return {**audit, 'status': 'review' if any(row['status'] != 'answered' for row in rows) else 'answered',
            'answer': ' '.join(row['answer'] for row in rows), 'items': rows}


def run(profile, source, output):
    active, previous = map(read, (profile, source))
    if not previous['complete'] or previous['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the item and revision binding verification')
    et, ppu, expected = fixture('subsecao', SERVICES[0])
    description = 'Conferir arquivos | Equipamento: BOMBA-NORTE-03 | Local de execução: OFICINA-01'
    scope = next(row for row in et['content']['sections'] if row['number'] == expected['scope_ref'])
    scope['content'] = (f'Item {ITEM}: Serviço: {description}; Unidade: {SERVICES[0][1]}; '
                        f'Quantidade: {expected["et_quantity"]}')
    row = ppu['content']['ppu_items'][0]
    row.update(description=description, sourceSection6Excerpt=scope['content'],
               estimatedQuantity=int(expected['et_quantity']))

    def change(text=description, **fields):
        result = deepcopy(ppu)
        result['content']['ppu_items'][0].update(description=text, **fields)
        return result

    def compare_pair(proposal, *, identity_proposal=None, asked=ITEM):
        docs = {document['id']: document for document in (et, proposal)}
        def lookup(document_id):
            return docs[document_id], document_id + '.json'

        audit = pair_quantity(lookup, {'et': revision(et), 'ppu': revision(proposal), 'item': asked})
        selected = identity_proposal if identity_proposal is not None else proposal
        identity = compare(et, selected, request_for(et, selected, item=asked))
        return audit, explain(audit, identity)

    wrong_asset = description.replace('BOMBA-NORTE-03', 'BOMBA-NORTE-030')
    wrong_location = description.replace('OFICINA-01', 'OFICINA-10')
    cases = {
        'aligned': compare_pair(ppu), 'asset': compare_pair(change(wrong_asset)),
        'location_and_quantity': compare_pair(change(wrong_location, estimatedQuantity=int(expected['et_quantity']) + 1)),
        'asset_and_unit': compare_pair(change(wrong_asset, unit='metro')),
        'missing_structured_text': compare_pair(change('Conferir arquivos da coleção')),
        'financial_text': compare_pair(change(wrong_asset + ' | preço R$ 20')),
        'other_revision_same_timestamp': compare_pair(ppu, identity_proposal=change(wrong_asset)),
        'neighbor_requested': compare_pair(change(wrong_asset), asked='2.05'),
    }
    checks = {name: cases[name][0] == cases[name][1] for name in (
        'aligned', 'missing_structured_text', 'financial_text', 'other_revision_same_timestamp', 'neighbor_requested',
    )}
    for name, field, finding in (('asset', 'asset', 'ppu_description_mismatch'),
                                 ('location_and_quantity', 'location', 'quantity_conflict'),
                                 ('asset_and_unit', 'asset', 'unit_conflict')):
        audit, updated = cases[name]
        checks[name] = (updated.get('identity_conflicts') == [field] and updated['status'] == 'review'
                        and finding in {row['code'] for row in updated['findings']}
                        and updated['findings'] == audit['findings'] and updated['comparison'] == audit['comparison']
                        and updated['answer'].startswith(audit['answer']))
    _, asset = cases['asset']
    checks['literal_double_citation'] = all(
        asset['identity_evidence'][role]['asset']['quote'] in asset['answer'] for role in ('et', 'ppu')
    )
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': all(checks.values()), 'promoted': False, 'fictional': True,
              'passed': sum(checks.values()), 'checks': checks,
              'cases': {name: {'before': before, 'after': after} for name, (before, after) in cases.items()}}
    write_report(output, report)
    print(f"Comparison explanation: {report['passed']}/{len(checks)}", flush=True)
    for name, passed in checks.items():
        if not passed:
            print(name, cases.get(name), flush=True)
    return report['complete']


def run_items(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the single-item explanation report')
    et, ppu, expected = fixture('subsecao', SERVICES[0])
    target = next(row for row in et['content']['sections'] if row['number'] == expected['scope_ref'])
    descriptions = {
        ITEM: 'Conferir arquivos | Equipamento: BOMBA-NORTE-03 | Local de execução: OFICINA-01',
        '2.05': 'Conferir embalagens | Equipamento: MOTOR-AREIA-02 | Local de execução: RESERVA-SUL-02',
        '2.06': 'Conferir etiquetas | Equipamento: BOMBA-NORTE-030 | Local de execução: OFICINA-10',
    }
    unit = SERVICES[0][1]

    def item_scope(item):
        return f'Item {item}: Serviço: {descriptions[item]}; Unidade: {unit}; Quantidade: 8'

    target['content'] = '\n'.join(item_scope(item) for item in descriptions)
    ppu['content']['ppu_items'] = [
        {'itemNumber': item, 'unit': unit, 'estimatedQuantity': 8, 'description': text,
         'sourceSection6Excerpt': item_scope(item)} for item, text in descriptions.items()
    ]
    disputed = deepcopy(ppu)
    first, second, third = disputed['content']['ppu_items']
    first['description'] = first['description'].replace('BOMBA-NORTE-03', 'BOMBA-NORTE-030')
    second['description'] = second['description'].replace('RESERVA-SUL-02', 'OFICINA-01')
    second['estimatedQuantity'] = 9
    third['description'] = 'Conferir etiquetas | Equipamento: BOMBA-NORTE-030 | Local de execução: OFICINA-10'

    def ask(document, items, *, alternate=None, wrong_item=None):
        docs = {payload['id']: payload for payload in (et, document)}
        def lookup(identifier):
            return docs[identifier], identifier + '.json'

        audit = pair_quantity(lookup, {'et': revision(et), 'ppu': revision(document), 'items': items})
        comparison = {key: compare(et, document, request_for(et, document, item=key)) for key in items}
        if alternate is not None:
            comparison[ITEM] = compare(et, alternate, request_for(et, alternate, item=ITEM))
        if wrong_item is not None:
            comparison[ITEM] = comparison[wrong_item]
        return audit, explain_items(audit, comparison)

    requested = ['2.06', '2.05', ITEM, '2.07']
    cases = {'mixed': ask(disputed, requested), 'aligned': ask(ppu, [ITEM, '2.05']),
             'stale': ask(disputed, requested, alternate=ppu),
             'neighbor': ask(disputed, requested, wrong_item='2.05'),
             'duplicate': ask(disputed, [ITEM, ITEM])}
    original, result = cases['mixed']
    rows = {row['item']: row for row in result['items']}
    baseline = {row['item']: row for row in original['items']}
    checks = {
        'request_order': [row['item'] for row in result['items']] == requested,
        'group_status': result['status'] == 'review' and result['documents'] == original['documents'],
        'asset_only': rows[ITEM].get('identity_conflicts') == ['asset'] and 'RESERVA-SUL-02' not in rows[ITEM]['answer'],
        'location_only': rows['2.05'].get('identity_conflicts') == ['location'],
        'quantity_review': 'quantity_conflict' in {row['code'] for row in rows['2.05'].get('findings', [])}
        and rows['2.05']['findings'] == baseline['2.05']['findings'],
        'matched_item_preserved': rows['2.06'] == baseline['2.06'] and rows['2.06']['status'] == 'answered',
        'unknown_item_preserved': rows['2.07'] == baseline['2.07'] and rows['2.07']['reason'] == 'item_not_found',
        'aligned_preserved': cases['aligned'][0] == cases['aligned'][1] and cases['aligned'][1]['status'] == 'answered',
        'stale_conflict_removed': cases['stale'][1]['items'][2] == baseline[ITEM]
        and cases['stale'][1]['items'][1] == rows['2.05'],
        'neighbor_conflict_removed': cases['neighbor'][1]['items'][2] == baseline[ITEM]
        and cases['neighbor'][1]['items'][1] == rows['2.05'],
        'duplicate_request_preserved': cases['duplicate'][0] == cases['duplicate'][1]
        and cases['duplicate'][1].get('reason') == 'gps_invalid_request',
    }
    result = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': all(checks.values()), 'promoted': False, 'fictional': True,
              'passed': sum(checks.values()), 'checks': checks,
              'cases': {name: {'before': before, 'after': after} for name, (before, after) in cases.items()}}
    write_report(output, result)
    print(f"Multi-item comparison explanation: {result['passed']}/{len(checks)}", flush=True)
    if not result['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
    return result['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--multiple', action='store_true')
    args = parser.parse_args()
    verify = run_items if args.multiple else run
    if not verify(args.profile, args.source, args.output):
        raise SystemExit(1)

"""Compose a local multi-turn audit with controlled ET/PPU identity wording."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_identity_document_drafts import draft_from_exports, fixture
from tools.verify_kuma_mixed_session import revision


def explain_session_items(audit, et, ppu, request, registry):
    """Add identity notes only to audited items of the same revisions."""
    if 'items' not in audit:
        return audit
    rows = []
    for row in audit['items']:
        if not row.get('documents') or any(f['code'] in {'financial_field', 'financial_text'}
                                           for f in row.get('findings', ())):
            rows.append(row)
            continue
        selected = {role: {**request[role], 'id': request[role]['document_id']} for role in ('et', 'ppu')}
        identity = draft_from_exports(et, ppu, {**selected, 'item': row['item']}, registry)
        keys = ('id', 'updated_at', 'document_sha256')
        if (identity.get('reason') != 'identity_conflict' or identity['item'] != row['item']
                or any(not row['documents'][role].get(key) or row['documents'][role][key] != identity['documents'][role].get(key)
                       for role in ('et', 'ppu') for key in keys)):
            rows.append(row)
            continue
        notes = ' '.join(statement['text'] for statement in identity['statements'])
        rows.append({**row, 'status': 'review', 'answer': f'{row["answer"]} {notes}',
                     'identity_statements': identity['statements']})
    if rows == audit['items']:
        return audit
    return {**audit, 'status': 'review', 'answer': ' '.join(row['answer'] for row in rows), 'items': rows}


def run(profile, source, output):
    active, prior = read(profile), read(source)
    if (not prior['complete'] or prior['promoted'] or not prior['fictional'] or prior['exact'] != len(prior['cases'])
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the completed document extraction and drafting report')
    et, ppu, registry, item, _, codes = fixture(8, 'organização de porta-mapas', 'asset')
    second, aligned, absent = '8.08', '8.09', '8.10'
    section = et['content']['sections'][0]
    descriptions = ppu['content']['ppu_items']
    old_location, = registry['location']
    changed_location = 'FICTICIO-LOCAL-ANEXO-08'
    registry['location'].add(changed_location)
    neighbor_text = descriptions[1]['description']
    section['content'] += f'\nItem {aligned}: Serviço: {neighbor_text}; Unidade: lote; Quantidade: 4'
    descriptions.append({'itemNumber': aligned, 'description': neighbor_text})
    for row in descriptions:
        row.update(unit='lote', estimatedQuantity=4,
                   sourceSection6Excerpt=next(line for line in section['content'].splitlines()
                                              if line.startswith(f'Item {row["itemNumber"]}:')))
    descriptions[0]['estimatedQuantity'] = 7
    descriptions[1].update(description=neighbor_text.replace(old_location, changed_location), unit='metro')
    documents = {document['id']: document for document in (et, ppu)}

    def lookup(identifier):
        return documents[identifier], identifier + '.json'

    def ask(question, items, *, evidence_ppu=ppu):
        request = {'question': question, 'items': items, 'et': revision(et), 'ppu': revision(ppu)}
        baseline = pair_quantity(lookup, request)
        result = explain_session_items(baseline, et, evidence_ppu, request, registry)
        return {'question': question, 'request': request, 'baseline': baseline, 'response': result}

    exchanges = {
        'mixed': ask('O que falta conferir nestes itens da ET e da PPU?', [second, item, absent, aligned]),
        'follow_up': ask('Confira só o item 8.07.', [item]),
        'duplicate': ask('Confira os dois lançamentos do item 8.07.', [item, item]),
        'commercial': ask('Qual o preço do item 8.07?', [item]),
        'execution': ask('O item 8.07 foi executado?', [item]),
    }
    other_revision = deepcopy(ppu)
    other_revision['content']['ppu_items'][0]['estimatedQuantity'] = 9
    exchanges['stale'] = ask('Confira os itens 8.07 e 8.08.', [item, second], evidence_ppu=other_revision)
    mixed = exchanges['mixed']
    base = {row['item']: row for row in mixed['baseline']['items']}
    rows = {row['item']: row for row in mixed['response']['items']}
    follow_up, = exchanges['follow_up']['response']['items']
    checks = {
        'request_order': list(rows) == [second, item, absent, aligned],
        'preserve_audit_references': mixed['response']['documents'] == mixed['baseline']['documents'],
        'asset_on_requested_item': [s['field'] for s in rows[item].get('identity_statements', ())] == ['asset']
        and all(code in rows[item]['answer'] for code in codes.values()) and changed_location not in rows[item]['answer'],
        'location_on_neighbor': [s['field'] for s in rows[second].get('identity_statements', ())] == ['location']
        and changed_location in rows[second]['answer'] and codes['et'] not in rows[second]['answer'],
        'quantity_and_unit_preserved': {'quantity_conflict'} <= {f['code'] for f in rows[item].get('findings', ())}
        and {'unit_conflict'} <= {f['code'] for f in rows[second].get('findings', ())}
        and all(rows[k]['findings'] == base[k]['findings'] and rows[k]['answer'].startswith(base[k]['answer'])
                for k in (item, second)),
        'literal_citations': all(f['citations']['et']['ref'] == '6.2' and f['citations']['ppu']['ref'] == f'Item {k} / descrição'
                                 for k in (item, second) for f in rows[k].get('identity_statements', ())),
        'aligned_item_preserved': rows[aligned] == base[aligned] and rows[aligned]['status'] == 'answered',
        'absent_item_preserved': rows[absent] == base[absent] and rows[absent]['reason'] == 'item_not_found',
        'follow_up_keeps_same_evidence': follow_up == rows[item],
        'review_status': mixed['response']['status'] == 'review',
    }
    for name in ('duplicate', 'commercial', 'execution', 'stale'):
        checks[name] = exchanges[name]['baseline'] == exchanges[name]['response']
    for name, reason in (('duplicate', 'gps_invalid_request'), ('commercial', 'gps_commercial_evidence_required'),
                         ('execution', 'execution_evidence_required')):
        checks[name] &= exchanges[name]['response'].get('reason') == reason
    report = {'complete': all(checks.values()), 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'checks': checks, 'passed': sum(checks.values()), 'exchanges': exchanges}
    write_report(output, report)
    print(f"Mixed identity audit session: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for arg in ('profile', 'source', 'output'):
        parser.add_argument(arg, type=Path)
    run(**vars(parser.parse_args()))

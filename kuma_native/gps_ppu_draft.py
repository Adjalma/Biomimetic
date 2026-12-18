"""Assemble a technical PPU draft from the approved scope of an exported GPS ET."""

import argparse
import json
from pathlib import Path

from .contract_evaluation import inspect_answer
from .document_evidence import DocumentReview
from .gps_contract import (_formatted_quantity, _scope_table_rows, confirmed_gps_unit, et_activity_items, gps_document_sha256,
                           gps_evidence_lines, gps_sections, read_gps_export, select_gps_snapshot)
from .gps_quantity_pair import _contract_number
from .verified_quantities import read_quantity


def _item_draft(item, scope, priced_quotes):
    service, quantity, unit = (scope[field] for field in ('service', 'quantity', 'unit'))
    row = {'itemNumber': str(item), 'description': None, 'unit': None, 'quantity': None,
           'sourceSection6Excerpt': None}
    checked = inspect_answer('', service.quote, '')
    if (checked['monetary_amount_detected'] or checked['price_column_detected']
        or (service.ref, service.quote) in priced_quotes):
        return row, ['scope_has_financial_text']
    row['description'] = service.text
    row['sourceSection6Excerpt'] = service.quote
    row['unit'] = confirmed_gps_unit(unit.text)
    reading = read_quantity(quantity.text)
    if formatted := _formatted_quantity(reading, row['unit']):
        row['quantity'], row['unit'] = formatted
        return row, []
    issues = []
    if row['unit'] is None:
        issues.append('unit_unconfirmed')
    if reading.value is None or row['unit'] is not None:
        issues.append('quantity_unconfirmed')
    return row, issues


def approved_et_scope(et_payload, *, et_version):
    """Bind explicitly structured scope and flag rows from priced tables."""
    et, snapshot = select_gps_snapshot(et_payload, **et_version)
    if et['document_type'] not in ('ET', 'especificacao_tecnica'):
        raise DocumentReview('gps_draft_needs_et')
    content = et['content']
    scope = et_activity_items(content, snapshot['source'])
    if not scope:
        raise DocumentReview('gps_pair_et_scope_unavailable')
    if 'document_sha256' not in snapshot:
        snapshot['document_sha256'] = gps_document_sha256(et)
    priced_quotes = set()
    for ref, section in gps_sections(content):
        text = section.get('content')
        if (ref.split('.')[0] != '6' or section.get('status') not in (None, 'complete', 'approved', 'published')
            or not isinstance(text, str)):
            continue
        visible = list(gps_evidence_lines(text))
        for index, _, heading in _scope_table_rows(visible):
            if inspect_answer('', heading, '')['price_column_detected']:
                priced_quotes.add((ref, visible[index]))
    return et, snapshot, scope, priced_quotes


def draft_gps_ppu(et_payload, *, et_version, ppu_id, ppu_updated_at):
    """Read a named approved ET revision and return a local draft."""
    et, snapshot, scope, priced_quotes = approved_et_scope(et_payload, et_version=et_version)
    if (not isinstance(ppu_id, str) or not ppu_id.strip() or ppu_id == snapshot['id']
        or not isinstance(ppu_updated_at, str) or not ppu_updated_at.strip()):
        raise DocumentReview('gps_invalid_ppu_draft_revision')
    contract = _contract_number(et)
    rows, findings = [], []
    for item, evidence in scope.items():
        row, issues = _item_draft(item, evidence, priced_quotes)
        rows.append(row)
        if issues:
            findings.append({'item': str(item), 'source': snapshot['source'], 'ref': evidence['service'].ref,
                             'issues': issues})
    document = {'id': ppu_id, 'updated_at': ppu_updated_at, 'document_type': 'PPU', 'status': 'draft',
                'content': {'contract_number': contract, 'ppu_items': rows}}
    return {'document': document, 'source_et': snapshot, 'pending': findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('et', type=Path)
    parser.add_argument('--et-revision', nargs=2, required=True, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    parser.add_argument('--et-sha256', help='Fingerprint of the previously selected ET')
    parser.add_argument('--ppu-revision', nargs=2, required=True, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    args = parser.parse_args()
    version = {'expected_id': args.et_revision[0], 'expected_updated_at': args.et_revision[1],
               'source': str(args.et), 'expected_document_sha256': args.et_sha256}
    try:
        result = draft_gps_ppu(read_gps_export(args.et), et_version=version, ppu_id=args.ppu_revision[0],
                               ppu_updated_at=args.ppu_revision[1])
    except (OSError, DocumentReview) as error:
        result = {'status': 'review', 'reason': str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document'}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

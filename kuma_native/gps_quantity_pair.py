"""Compare explicit ET scope quantities with a pinned GPS PPU proposal."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .document_evidence import DocumentReview
from .gps_contract import (_item_fields, canonical_gps_unit, confirmed_gps_unit, et_activity_items,
                           gps_document_sha256, read_gps_export, select_gps_snapshot)
from .verified_quantities import read_quantity


def _contract_number(payload):
    numbers = {value.strip() for value in (
        payload.get('contract_number'), payload['content'].get('contract_number'),
    ) if isinstance(value, str) and value.strip()}
    if len(numbers) != 1:
        raise DocumentReview('gps_pair_unconfirmed_contract')
    return next(iter(numbers))


def _comparison(et, ppu):
    if et is None:
        return 'unanchored_item'
    if ppu is None:
        return 'missing_ppu_item'
    left = read_quantity(et['quantity'].text).value
    et_unit = confirmed_gps_unit(et['unit'].text)
    if 'quantity' not in ppu or left is None or et_unit is None:
        return 'quantity_unconfirmed'
    if et_unit != canonical_gps_unit(ppu['unit'].text):
        return 'unit_conflict'
    right = read_quantity(ppu['quantity'].text, 'pt-BR').value
    return 'quantity_conflict' if left != right else 'matched_quantity'


def compare_gps_quantity_pair(et_payload, ppu_payload, *, et_version, ppu_version):
    """Keep the approved ET scope and the PPU proposal on separate evidence paths."""
    et, et_snapshot = select_gps_snapshot(et_payload, **et_version)
    ppu, ppu_snapshot = select_gps_snapshot(ppu_payload, allow_proposal=True, **ppu_version)
    if et['document_type'] not in ('ET', 'especificacao_tecnica') or ppu['document_type'] not in ('PPU', 'planilha_precos'):
        raise DocumentReview('gps_pair_wrong_document_roles')
    contract = _contract_number(et)
    if _contract_number(ppu) != contract:
        raise DocumentReview('gps_pair_different_contracts')
    fingerprint = et_snapshot.get('document_sha256') or gps_document_sha256(et)
    identity = et_snapshot['id'], et_snapshot['updated_at'], fingerprint
    for declared in (candidate['source_et'] for candidate in (ppu_payload, ppu) if 'source_et' in candidate):
        if not isinstance(declared, dict) or (
            declared.get('id'), declared.get('updated_at'), declared.get('document_sha256')
        ) != identity:
            raise DocumentReview('gps_ppu_source_et_mismatch')
    source = et_activity_items(et['content'], et_snapshot['source'])
    if not source:
        raise DocumentReview('gps_pair_et_scope_unavailable')
    proposal = _item_fields(ppu['content'], ppu_snapshot['source'])
    results = []
    for item in dict.fromkeys((*source, *proposal)):
        left, right = source.get(item), proposal.get(item)
        results.append({'item': str(item), 'status': _comparison(left, right),
                        'et': {field: asdict(span) for field, span in (left or {}).items()},
                        'ppu': {field: asdict(span) for field, span in (right or {}).items()}})
    return {'scope': 'quantity_comparison', 'contract_number': contract,
            'documents': {'et': et_snapshot, 'ppu': ppu_snapshot}, 'items': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('et', type=Path)
    parser.add_argument('ppu', type=Path)
    parser.add_argument('--et-revision', nargs=2, required=True, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    parser.add_argument('--ppu-revision', nargs=2, required=True, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    args = parser.parse_args()

    def version(path, identity):
        return {'expected_id': identity[0], 'expected_updated_at': identity[1], 'source': str(path)}

    try:
        result = compare_gps_quantity_pair(read_gps_export(args.et), read_gps_export(args.ppu),
                                           et_version=version(args.et, args.et_revision),
                                           ppu_version=version(args.ppu, args.ppu_revision))
    except (OSError, DocumentReview) as error:
        result = {'status': 'review', 'reason': str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document'}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

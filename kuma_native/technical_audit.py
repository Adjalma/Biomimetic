"""Experimental evidence checks between scoped ET items and a technical PPU."""
from decimal import Decimal, InvalidOperation
import re

from .contract_evaluation import inspect_answer


def _quantity(value):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip().replace(',', '.'))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def _text(value):
    return ' '.join(str(value or '').split()).casefold()


def _indexed(rows, duplicate):
    result = {}
    for row in rows:
        identifier = row['item']
        if not isinstance(identifier, str) or not re.fullmatch(r'[1-9]\d*(?:\.\d+)*', identifier):
            raise ValueError('Use explicit item identifiers')
        if identifier in result:
            duplicate.add(identifier)
        else:
            result[identifier] = row
    return result


def audit_technical_pair(source, proposed_ppu, measurements, technical_text=''):
    """Check represented facts only; unresolved issues require review."""
    result = []

    def flag(code, item, expected=None):
        result.append({'code': code, 'item': item, 'source_fact': expected})

    duplicate = set()
    confirmed = _indexed(source, duplicate)
    if duplicate or not confirmed:
        raise ValueError('ET scope must provide unique explicit items')
    proposed = _indexed(proposed_ppu, duplicate)
    checked_measurement = _indexed(measurements, duplicate)
    for item in sorted(duplicate):
        flag('duplicate_item', item)
    for item in sorted(proposed.keys() - confirmed.keys()):
        flag('unanchored_item', item)
    for item in sorted(checked_measurement.keys() - confirmed.keys()):
        flag('unanchored_measurement', item)
    for item, fact in confirmed.items():
        row = proposed.get(item)
        measurement = checked_measurement.get(item)
        if row is None:
            flag('missing_item', item, fact['service'])
            continue
        if _text(fact['service']) != _text(row.get('service')):
            flag('changed_service', item, fact['service'])
        if not _text(fact.get('unit')):
            flag('unit_unconfirmed', item)
        elif _text(fact['unit']) != _text(row.get('unit')):
            flag('unit_conflict', item, fact['unit'])
        quantity = _quantity(fact.get('quantity'))
        if quantity is None:
            flag('quantity_unconfirmed', item)
        elif quantity != _quantity(row.get('quantity')):
            flag('quantity_conflict', item, fact['quantity'])
        if measurement is None:
            flag('missing_measurement', item)
        elif _text(measurement.get('unit')) != _text(fact.get('unit')):
            flag('measurement_unit_conflict', item, fact['unit'])
        if not _text(fact.get('acceptance')) or (
            measurement is not None and _text(measurement.get('evidence')) != _text(fact['acceptance'])
        ):
            flag('acceptance_evidence_unconfirmed', item, fact.get('acceptance'))
    for row in proposed_ppu:
        financial = {'price', 'unitprice', 'totalprice', 'currency'}
        if any(key.replace('_', '').casefold() in financial and value not in (None, '')
               for key, value in row.items()):
            flag('financial_field', row['item'])
    supplied = '\n'.join(str(fact.get('references', '')) for fact in confirmed.values())
    payload = '\n'.join([
        technical_text,
        *(str(row.get('service', '')) for row in proposed_ppu),
        *(str(row.get('evidence', '')) for row in measurements),
    ])
    checks = inspect_answer('', payload, supplied)
    if checks['monetary_amount_detected'] or checks['price_column_detected']:
        flag('financial_text', None)
    for ref in checks['unprovided_reference_identifiers']:
        flag('unverified_reference', None, ref)
    return {'status': 'review' if result else 'checks_passed', 'findings': result}

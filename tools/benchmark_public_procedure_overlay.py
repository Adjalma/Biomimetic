"""Apply fictional PPU edits to quantities and units from verified public PNCP records."""
import argparse
from decimal import Decimal
import json
from pathlib import Path

from kuma_native.long_training import file_hash
from kuma_native.procedure_planning import plan_audit
from kuma_native.public_procurement import pncp_items
from tools.train_procedure_staircase import write_report


NAMES = ('official-materials', 'ufsm-equipment', 'ufsm-laundry', 'jfrj-maintenance', 'school-food')


def checked_contract(directory, name, metadata):
    filename = f'{name}-items.json'
    path = directory/filename
    if file_hash(path) != metadata['files_sha256'][filename]:
        raise ValueError(f'Public source modified for {name}')
    rows = json.loads(path.read_text(), parse_float=Decimal)
    return pncp_items(rows, metadata['sources']['items'])


def fixtures(identifier, item):
    key = str(identifier)
    quantity = item['quantity'].text
    et = {'item': key, 'service': 'item de referência do ensaio', 'unit': item['unit'].text,
          'quantity': quantity, 'acceptance': 'registro fictício de teste'}
    ppu = {k: v for k, v in et.items() if k != 'acceptance'}
    ppu['quantity'] = quantity.replace(',', '.')
    measure = {'item': key, 'unit': ppu['unit'], 'evidence': et['acceptance']}
    yield 'verified_equivalence', et, ppu, measure, None, None
    mismatch = format(Decimal(ppu['quantity']) + Decimal('1.5'), 'f')
    yield 'altered_ppu_quantity', et, {**ppu, 'quantity': mismatch}, measure, 'quantity_conflict', None
    yield 'missing_et_quantity', {**et, 'quantity': None}, ppu, measure, 'quantity_unconfirmed', None
    yield 'unknown_ppu_number_format', et, {**ppu, 'quantity': '103.500'}, measure, None, 'proposal_quantity_unconfirmed'
    yield 'changed_unit', et, {**ppu, 'unit': 'unidade fictícia divergente'}, measure, 'unit_conflict', None


def run(root, output):
    manifest = json.loads((root/'manifest.json').read_bytes())
    results = []
    for name in NAMES:
        items = checked_contract(root, name, manifest[name])
        for identifier, row in items.items():
            for kind, et, ppu, measure, code, unresolved in fixtures(identifier,row):
                formats = ('pt-BR','unknown' if unresolved else 'machine')
                plans, review = plan_audit([et],[ppu],[measure],quantity_formats=formats)
                observed = [r.code for r in plans]
                pending = [r['code'] for r in review]
                ok = (observed == ([] if unresolved else [code])
                      and pending == ([unresolved] if unresolved else []))
                results.append({'notice': name, 'item': identifier, 'case': kind, 'expected': code,
                                'expected_review': unresolved, 'observed': observed, 'review': pending,
                                'quantity_ref': row['quantity'].ref, 'source': row['quantity'].source, 'valid': ok})
    summary = {'notices': len(NAMES), 'scenarios': len(results), 'correct': sum(row['valid'] for row in results),
               'scope': 'Public item IDs, quantities and units with fictional ET/PPU edits and measurement evidence.',
               'records': results}
    write_report(output,summary)
    print({k: v for k, v in summary.items() if k != 'records'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    run(args.root,args.output)

"""Compute ET/PPU findings and return only the evidence needed to explain each one."""
from .gps_workflow import audit_gps_workflow
from .verified_quantities import compare_quantities, quantity_label


def focused_gps_audit(et, ppu, *, et_version, ppu_version):
    audit = audit_gps_workflow(et, ppu, et_version=et_version, ppu_version=ppu_version)
    items = {row['item']: row for row in audit['items']}
    findings = []
    for finding in audit['findings']:
        item = items.get(finding['item'], {})
        evidence = []
        calculation = None
        if finding['code'] == 'quantity_conflict':
            left, right = item['et']['quantity'], item['ppu']['quantity']
            decision, a, b = compare_quantities(left['text'], right['text'], ppu_format='pt-BR')
            if decision == 'different':
                unit = item['et']['unit']['text']
                calculation = {'et': quantity_label(a.value, unit), 'ppu': quantity_label(b.value, unit),
                               'difference': quantity_label(abs(b.value-a.value), unit)}
            evidence = [left, right]
        elif finding['code'] == 'unit_conflict':
            evidence = [span for span in (item.get('et', {}).get('unit'), item.get('ppu', {}).get('unit')) if span]
        elif finding['code'] == 'measurement_unit_conflict':
            evidence = list(finding['units'].values())
        elif finding['code'] == 'incomplete_measurement':
            evidence = [item['measurement'][finding['pending_fields'][0]]]
        elif finding['code'] in ('missing_ppu_item', 'missing_measurement', 'missing_ppu_source'):
            if span := item.get('et', {}).get('service'):
                evidence = [span]
        findings.append({'code': finding['code'], 'item': finding['item'], 'ref': finding['ref'],
                         'source': finding['source'], 'action': finding['action'],
                         'calculation': calculation, 'evidence': evidence})
    return {'status': audit['status'], 'sections': len(audit['sections_present']), 'items': len(items),
            'matched_quantities': sum(row['status'] == 'matched_quantity' for row in items.values()),
            'measurement_links': sum('measurement' in row for row in items.values()),
            'findings': findings, 'documents': audit['documents']}

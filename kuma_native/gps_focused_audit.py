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
        findings.append({'code': finding['code'], 'item': finding['item'], 'ref': finding['ref'],
                         'source': finding['source'], 'action': finding['action'],
                         'calculation': calculation, 'evidence': evidence})
    return {'status': audit['status'], 'sections': len(audit['sections_present']), 'items': len(items),
            'matched_quantities': sum(row['status'] == 'matched_quantity' for row in items.values()),
            'measurement_links': sum('measurement' in row for row in items.values()),
            'findings': findings, 'documents': audit['documents']}

"""Build a technical PPU preview and link its rows to the selected ET measurement criteria."""

from dataclasses import asdict

from .contract_evaluation import inspect_answer
from .document_evidence import DocumentReview
from .gps_contract import _key, _sections, gps_measurement_records
from .gps_ppu_draft import _item_draft, approved_et_scope
from .gps_workflow import _confirmed_sections, _incorporated_activities, _service_description


def preview_gps_ppu(document, *, et_version):
    et, source, scope, priced = approved_et_scope(document, et_version=et_version)
    content = et['content']
    sections = {}
    for ref, text in _confirmed_sections(content):
        if ref.split('.')[0] in {'6', '11'}:
            sections.setdefault(ref, set()).add(text)
    if any(len(versions) > 1 for versions in sections.values()):
        raise DocumentReview('gps_conflicting_section')

    incorporated = _incorporated_activities(sections, {str(item) for item in scope})
    candidates = {item: _item_draft(item, spans, priced) for item, spans in scope.items()}
    fields_by_item = {item: {'unit': scope[item]['unit']} for item, (_, issues) in candidates.items() if not issues}
    _sections(content, source['source'], fields_by_item, has_et_scope=True, describe_measurement_review=True,
              include_clauses=False)
    rows = []
    for item, (candidate, issues) in candidates.items():
        spans = scope[item]
        entry = {'item': str(item), 'description': candidate['description'], 'quantity': candidate['quantity'],
                 'unit': candidate['unit'], 'scope_quote': candidate['sourceSection6Excerpt'],
                 'scope_ref': spans['service'].ref,
                 'status': 'review', 'pending': list(issues), 'measurement': None, 'incorporated_into': None}
        rows.append(entry)
        if issues:
            continue
        parents = incorporated.get(_service_description(entry['description']), {})
        if parents and set(parents) != {str(item)}:
            entry['quantity'] = entry['unit'] = None
            if len(parents) == 1:
                (parent, (ref, quote)), = parents.items()
                entry['status'] = 'incorporated'
                entry['incorporated_into'] = {'item': parent, 'ref': ref, 'quote': quote}
            else:
                entry['pending'].append('incorporated_activity_conflicting_parents')
            continue
        fields = fields_by_item[item]
        measurement = fields.get('measurement')
        if not measurement:
            entry['pending'].append(fields.get('measurement_review', {}).get('code', 'missing_measurement'))
            continue
        inspection = inspect_answer('', measurement['acceptance'].quote, '')
        if inspection['monetary_amount_detected'] or inspection['price_column_detected']:
            entry['pending'].append('scope_has_financial_text')
            continue
        entry['measurement'] = {name: asdict(span) for name, span in measurement.items()}
        entry['status'] = 'verified'

    by_item = {row['item']: row for row in rows}
    chained = [row for row in rows if row['incorporated_into'] and
               by_item[row['incorporated_into']['item']]['status'] == 'incorporated']
    for row in chained:
        row.update(status='review', pending=['incorporated_activity_conflicting_parents'], incorporated_into=None)
    active = {row['item'] for row in rows if row['status'] != 'incorporated'}
    findings = []
    for ref, texts in sections.items():
        if ref.split('.')[0] != '11':
            continue
        text, = texts
        for values, quote in gps_measurement_records(text):
            item = _key(values['item'])
            if item and str(item) not in active:
                visible = None if inspect_answer('', quote, '')['monetary_amount_detected'] else quote
                findings.append({'item': str(item), 'ref': ref, 'quote': visible, 'code': 'unanchored_measurement'})
    complete = not findings and all(row['status'] != 'review' for row in rows)
    return {'status': 'verified' if complete else 'review', 'rows': rows, 'findings': findings, 'fonte': source}

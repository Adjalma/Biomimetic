"""Extract a PPU parcel from an approved ET and preserve its literal evidence."""

from .document_evidence import DocumentReview
from .gps_contract import _key, gps_document_sha256
from .gps_ppu_draft import _item_draft, approved_et_scope
from .gps_workflow import _confirmed_sections, _incorporated_activities, _service_description


def extract_gps_parcel(et_payload, *, et_version, item):
    """Resolve one explicit row against the selected revision."""
    key = _key(item)
    if not key:
        raise DocumentReview('gps_invalid_item')
    et, snapshot, scope, priced_quotes = approved_et_scope(et_payload, et_version=et_version)
    if 'document_sha256' not in snapshot:
        snapshot['document_sha256'] = gps_document_sha256(et)
    if key not in scope:
        raise DocumentReview('gps_parcel_not_found')

    spans = scope[key]
    row, issues = _item_draft(key, spans, priced_quotes)
    sources = {}
    for ref, text in _confirmed_sections(et['content']):
        sources.setdefault(ref, set()).add(text)
    if any(len(versions) > 1 for ref, versions in sources.items() if ref.split('.')[0] == '6'):
        raise DocumentReview('gps_pair_conflicting_et_scope')
    if row['description'] is not None:
        incorporated = _incorporated_activities(sources, {str(identifier) for identifier in scope})
        parents = incorporated.get(_service_description(row['description']), {})
        if any(parent != str(key) for parent in parents):
            issues.append('incorporated_activity')

    return {
        'status': 'review' if issues else 'verified',
        'atividade': str(key),
        'descricao': row['description'],
        'medicao_propria': None if issues else True,
        'quantidade': row['quantity'],
        'unidade': row['unit'],
        'evidencia': row['sourceSection6Excerpt'],
        'secao': spans['service'].ref if row['sourceSection6Excerpt'] is not None else None,
        'fonte': snapshot,
        'pendencias': issues,
    }

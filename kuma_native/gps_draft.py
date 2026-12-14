"""Prepare draft inputs from explicitly confirmed fields of an approved GPS ET."""
from dataclasses import asdict
import re

from .document_evidence import DocumentReview
from .gps_contract import (_sections, confirmed_gps_unit, et_activity_items, gps_execution_scope,
                           read_gps_export, select_gps_snapshot)


def load_gps_draft(path, *, expected_id, expected_updated_at, expected_document_sha256=None):
    payload, snapshot = select_gps_snapshot(read_gps_export(path), expected_id=expected_id,
                                           expected_updated_at=expected_updated_at, source=str(path),
                                           expected_document_sha256=expected_document_sha256)
    if payload['document_type'] not in ('ET', 'especificacao_tecnica'):
        raise DocumentReview('gps_draft_needs_et')
    content = payload['content']
    items = et_activity_items(content, snapshot['source'])
    if not items:
        raise DocumentReview('gps_pair_et_scope_unavailable')
    _sections(content, snapshot['source'], items, has_et_scope=True)
    scope = gps_execution_scope(content, snapshot['source'])
    tasks, sources = [], {}
    for item, facts in items.items():
        identifier = str(item)
        if not re.fullmatch(r'[1-9][0-9]*(?:\.[0-9]+)*', identifier):
            raise DocumentReview('gps_draft_unresolved_item')
        fields = {**scope, **facts}
        if confirmed_gps_unit(fields['unit'].text) is None:
            del fields['unit']
        tasks.append({'item': identifier, **{key: span.text for key,span in fields.items()}})
        sources[identifier] = {key: asdict(span) for key,span in fields.items()}
    return {'quantity_format': 'unknown', 'items': tasks}, snapshot, sources

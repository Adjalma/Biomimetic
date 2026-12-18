"""Compose a clause only after resolving three fields in the selected ET revision."""

from dataclasses import asdict
import re

from .contract_evaluation import inspect_answer
from .gps_contract import _key, _sections, gps_evidence_lines, gps_sections, measurement_value_pending
from .gps_parcel import extract_gps_parcel
from .grounded_reply import render_reply
from .public_procurement import SourceEvidence


_EXCLUSION = re.compile(
    r'\s*(?:Exclusão|Fora do escopo) do item (?P<item>[0-9a-z.]+)\s*:\s*(?P<text>.+)', re.I
)
_WORDING = 'A contratada deve executar [Q]. O escopo exclui [S]. O aceite exige [A].'


def draft_gps_clause(document, *, et_version, item):
    """Return an auditable draft or named reasons requiring human review."""
    parcel = extract_gps_parcel(document, et_version=et_version, item=item)
    activity = parcel['atividade']
    if parcel['pendencias']:
        return {'status': 'review', 'atividade': activity, 'pendencias': parcel['pendencias'], 'fonte': parcel['fonte']}
    version = parcel['fonte']
    key = _key(item)
    content = document.get('document', document)['content']
    unit = SourceEvidence(parcel['unidade'], parcel['evidencia'], version['source'], parcel['secao'])
    item_fields = {'unit': unit}
    _sections(content, version['source'], {key: item_fields}, has_et_scope=True, include_clauses=False)
    measurement = item_fields.get('acceptance')
    exclusions = {}
    for ref, section in gps_sections(content):
        text = section.get('content')
        if (ref.split('.')[0] != '6' or section.get('status') not in (None, 'approved', 'complete', 'published')
                or not isinstance(text, str)):
            continue
        for line in gps_evidence_lines(text):
            match = _EXCLUSION.fullmatch(line)
            if match and _key(match['item']) == key:
                value = match['text'].strip().rstrip('.').strip()
                exclusions.setdefault(value, SourceEvidence(value, line, version['source'], ref))

    issues = []
    if len(exclusions) > 1:
        issues.append('exclusion_conflict')
    elif not exclusions or measurement_value_pending(next(iter(exclusions))):
        issues.append('exclusion_unconfirmed')
    if measurement is None:
        issues.append('acceptance_unconfirmed')
    sources = list(exclusions.values())
    if measurement is not None:
        sources.append(measurement)
    if any(inspect_answer('', span.text, '')['monetary_amount_detected'] for span in sources):
        issues.append('scope_has_financial_text')
    if issues:
        return {'status': 'review', 'atividade': activity, 'pendencias': issues, 'fonte': version}

    exclusion = next(iter(exclusions.values()))
    quantity = SourceEvidence(f"{parcel['quantidade']} {parcel['unidade']}", parcel['evidencia'],
                              version['source'], parcel['secao'])
    facts = {'Q': quantity, 'S': exclusion, 'A': measurement}
    clause = render_reply(_WORDING, {field: span.text.rstrip('.') for field, span in facts.items()})
    return {'status': 'draft', 'atividade': activity, 'clausula': clause,
            'evidencias': {key: asdict(span) for key, span in facts.items()}, 'fonte': version}

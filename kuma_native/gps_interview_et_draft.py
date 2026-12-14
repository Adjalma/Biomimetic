"""Prepare a draft ET from confirmed facts in a selected local interview checkpoint."""

import argparse
import json
from pathlib import Path

from .contract_evaluation import inspect_answer
from .gps_contract import ET_SECTION_CODES
from .gps_interview import recommend_interview_action
from .gps_interview_checkpoint import load_interview_checkpoint


_SECTIONS = (
    ('2', 'objectDescription', ''),
    ('5', 'serviceLocation', 'Local de execução: '),
    ('9', 'serviceDuration', 'Prazo de execução: '),
    ('11', 'measurement', 'Critério de medição informado: '),
)

_INTERVIEW_FIELD_BY_SECTION = {
    'scope': 'objectDescription',
    'location': 'serviceLocation',
    'schedule': 'serviceDuration',
}
_FULL_SECTIONS = tuple(
    (str(number), _INTERVIEW_FIELD_BY_SECTION.get(code, code),
     {'location': 'Local de execução: ', 'schedule': 'Prazo de execução: '}.get(code, ''))
    for number, code in enumerate(ET_SECTION_CODES, 1)
)


def draft_et_from_interview(path, *, interview_id, revision, expected_sha256, et_id, et_updated_at, contract_number,
                            include_all_sections=False):
    """Carry current confirmed facts and their sources into a local working draft."""
    if not all(isinstance(value, str) and value.strip() for value in (et_id, et_updated_at, contract_number)):
        raise ValueError('Informe o identificador, o horário e o número da demanda da nova ET.')
    state = load_interview_checkpoint(path, interview_id=interview_id, revision=revision, expected_sha256=expected_sha256)
    applicable = set(state['checklist'])
    sections, sources, pending = [], {}, []
    for number, field, prefix in _FULL_SECTIONS if include_all_sections else _SECTIONS:
        if field not in applicable:
            sections.append({'number': number, 'status': 'pending', 'content': ''})
            pending.append({'section': number, 'field': field, 'reason': 'field_unavailable'})
            continue
        decision = recommend_interview_action(field, state['fields'].get(field, {}))
        if decision['action'] == 'preserve_confirmed':
            evidence = decision['confirmed']
            text = evidence['value']
            inspection = inspect_answer('', text, '')
            if not inspection['monetary_amount_detected'] and not inspection['price_column_detected']:
                sections.append({'number': number, 'status': 'draft', 'content': prefix + text})
                sources[number] = {'field': field, 'confirmed': evidence}
                continue
            reason = 'financial_text'
        else:
            reason = decision['action']
        sections.append({'number': number, 'status': 'pending', 'content': ''})
        pending.append({'section': number, 'field': field, 'reason': reason})
    if not include_all_sections:
        sections.append({'number': '6', 'status': 'pending', 'content': ''})
        pending.append({'section': '6', 'field': 'technical_items', 'reason': 'item_scope_required'})
    return {
        'document': {'id': et_id, 'updated_at': et_updated_at, 'document_type': 'ET', 'status': 'draft',
                     'content': {'contract_number': contract_number,
                                 'sections': sorted(sections, key=lambda row: int(row['number']))}},
        'interview': {'id': interview_id, 'revision': revision, 'sha256': expected_sha256},
        'provenance': sources, 'pending': pending,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('--interview', nargs=3, required=True, metavar=('INTERVIEW_ID', 'REVISION', 'SHA256'))
    parser.add_argument('--et-revision', nargs=2, required=True, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    parser.add_argument('--contract-number', required=True)
    parser.add_argument('--all-sections', action='store_true', help='Prepare all 13 sections from the applicable checklist.')
    args = parser.parse_args()
    identity, revision, checksum = args.interview
    try:
        result = draft_et_from_interview(args.checkpoint, interview_id=identity, revision=int(revision),
                                         expected_sha256=checksum, et_id=args.et_revision[0],
                                         et_updated_at=args.et_revision[1], contract_number=args.contract_number,
                                         include_all_sections=args.all_sections)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

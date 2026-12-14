"""Find a uniquely identified historical reference in a fictional GPS export."""

from collections import defaultdict
import re

from kuma_native.gps_interview import FIELDS, recommend_interview_action


LABELS = {label.casefold(): field for field, (label, _) in FIELDS.items()}
TABLE = re.compile(r'^\|\s*(?P<demand>[^|]+)\|\s*(?P<role>[^|]+)\|\s*(?P<revision>[^|]+)\|'
                   r'\s*(?P<field>[^|]+)\|\s*(?P<value>[^|]+)\|$')
LABELED = re.compile(r'^Demanda:\s*(?P<demand>[^;]+);\s*Origem:\s*(?P<role>[^;]+);\s*'
                     r'Revisão:\s*(?P<revision>[^;]+);\s*Campo:\s*(?P<field>[^;]+);\s*'
                     r'Valor:\s*(?P<value>.+)$', re.I)
ROLES = {'histórico': 'historical', 'confirmado': 'confirmed', 'proposta': 'proposed'}


def select_history(document, field, demand, revision):
    if field not in FIELDS or not all(isinstance(value, str) and value.strip() for value in (demand, revision)):
        raise ValueError('Expected a known field, a demand and an explicit revision')
    roles = defaultdict(dict)
    recognized = 0
    for number, line in enumerate(document.splitlines(), 1):
        match = TABLE.fullmatch(line.strip()) or LABELED.fullmatch(line.strip())
        if not match:
            continue
        recognized += 1
        record = {key: value.strip() for key, value in match.groupdict().items()}
        role = ROLES.get(record['role'].casefold())
        if (role is None or record['demand'] != demand or record['revision'] != revision
                or LABELS.get(record['field'].casefold()) != field or not record['value']):
            continue
        roles[role].setdefault(record['value'], {'value': record['value'], 'source': f'linha {number}',
                                                'revision': revision, 'quote': line, 'demand': demand})
    if any(len(values) > 1 for values in roles.values()):
        return {'status': 'review', 'reason': 'ambiguous_source',
                'answer': 'Encontrei valores divergentes no mesmo papel e revisão. Qual registro vale para este campo?'}
    evidence = {role: next(iter(values.values())) for role, values in roles.items()}
    action = recommend_interview_action(field, evidence)
    return {'status': 'selected' if evidence else 'review', 'action': action,
            **({'reason': 'no_matching_source' if recognized else 'unsupported_export_format'} if not evidence else {})}

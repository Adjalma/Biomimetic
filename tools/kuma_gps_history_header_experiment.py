"""Read a historical export by its header while preserving the cited line."""

import re

from kuma_native.gps_contract import _TABLE_RULE, _table_cells, _table_rows, gps_evidence_lines
from tools.kuma_gps_history_source_experiment import select_history


HEADERS = {
    'demanda': 'demand', 'id da demanda': 'demand', 'expediente': 'demand',
    'origem': 'role', 'papel': 'role', 'tipo de fonte': 'role',
    'revisão': 'revision', 'versão': 'revision', 'rev.': 'revision',
    'campo': 'field', 'atributo': 'field', 'campo técnico': 'field',
    'valor': 'value', 'referência': 'value', 'conteúdo': 'value',
}
ROLE_ALIASES = {'histórica': 'histórico', 'historico': 'histórico', 'histórica encerrada': 'histórico',
                'proposto': 'proposta', 'confirmada': 'confirmado'}


def select_history_by_header(document, field, demand, revision):
    original = document.splitlines()
    lines = list(gps_evidence_lines(document))
    transformed = {}
    for index, fields, _ in _table_rows(lines, HEADERS):
        if any(not value or ';' in value for key, value in fields.items() if key != 'value'):
            continue
        role = ROLE_ALIASES.get(fields['role'].casefold(), fields['role'])
        transformed[index] = (f'Demanda: {fields["demand"]}; Origem: {role}; Revisão: {fields["revision"]}; '
                              f'Campo: {fields["field"]}; Valor: {fields["value"]}')
    canonical = []
    in_header_table = False
    for index, line in enumerate(lines):
        cells = _table_cells(line)
        separator = _table_cells(lines[index + 1]) if index + 1 < len(lines) else []
        if cells and len(cells) == len(separator) and all(_TABLE_RULE.fullmatch(cell) for cell in separator):
            in_header_table = True
        elif not cells:
            in_header_table = False
        canonical.append(transformed.get(index, '' if in_header_table else line))
    result = select_history('\n'.join(canonical), field, demand, revision)
    for role in ('historical', 'confirmed', 'proposal'):
        evidence = result.get('action', {}).get(role)
        if evidence:
            index = int(re.fullmatch(r'linha (\d+)', evidence['source'])[1]) - 1
            evidence['quote'] = original[index]
    return result

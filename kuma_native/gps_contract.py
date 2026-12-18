"""Bind an explicitly selected GPS document snapshot to conversational evidence."""
from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import json
import re

from .contract_clauses import clause_fields, numbered_clauses
from .document_evidence import DocumentReview
from .public_procurement import SourceEvidence
from .verified_quantities import quantity_label, read_quantity


_ITEM = re.compile(r'[0-9][0-9a-z]*(?:\.[0-9][0-9a-z]*)*', re.ASCII | re.I)
_SECTION = re.compile(r'[0-9]+(?:\.[0-9]+)*', re.ASCII)
_EXECUTION_SCOPE = {
    '5': ('location', re.compile(r'^[ \t]*Local de execução[ \t]*:[ \t]*(?P<text>[^\r\n]+)$', re.I)),
    '9': ('period', re.compile(r'^[ \t]*(?:Período|Prazo) de execução[ \t]*:[ \t]*(?P<text>[^\r\n]+)$', re.I)),
}
GPS_EXECUTION_FIELDS = {'L': 'location', 'D': 'deadline'}
_DOCUMENT_TYPES = ('ET', 'PPU', 'especificacao_tecnica', 'planilha_precos', 'minuta_contratual')
ET_SECTION_CODES = (
    'intro', 'scope', 'references', 'definitions', 'location', 'activities', 'requirements',
    'team', 'schedule', 'subcontracting', 'measurement', 'contractor_obligations', 'petrobras_obligations',
)
_SECTION_NUMBERS = {code:str(index) for index,code in enumerate(ET_SECTION_CODES,1)}
_ACCEPTANCE = re.compile(
    r'^[ \t]*aceite[ \t]+(?:do[ \t]+)?item[ \t]+(?P<item>[0-9][0-9a-z.]*)'
    r'[ \t]*:[ \t]*(?P<text>[^\r\n]+)$',
    re.ASCII | re.I | re.M,
)
_ET_ITEM = re.compile(
    r'^[ \t]*Item[ \t]+(?P<item>[0-9][0-9a-z.]*)[ \t]*:[ \t]*'
    r'Serviço[ \t]*:[ \t]*(?P<service>[^;\r\n]+);[ \t]*'
    r'Unidade[ \t]*:[ \t]*(?P<unit>[^;\r\n]*);[ \t]*'
    r'Quantidade[ \t]*:[ \t]*(?P<amount>[^;\r\n]*)$', re.I | re.M,
)
_SCOPE_HEADERS = {
    'item': 'item', 'nº do item': 'item', 'código do item': 'item',
    'serviço': 'service', 'descrição do serviço': 'service', 'descrição': 'service', 'atividade': 'service',
    'unidade': 'unit', 'unid.': 'unit', 'unidade de medida': 'unit',
    'quantidade': 'amount', 'quantitativo': 'amount', 'qtd.': 'amount', 'quantidade estimada': 'amount',
}
_MEASUREMENT = re.compile(
    r'^[ \t]*Medição do item[ \t]+(?P<item>[0-9][0-9a-z.]*)(?:[ \t]+da PPU)?[ \t]*:[ \t]*'
    r'Unidade[ \t]*:[ \t]*(?P<unit>[^;\r\n]*);[ \t]*'
    r'Evento[ \t]*:[ \t]*(?P<event>[^;\r\n]*);[ \t]*'
    r'Evidência[ \t]*:[ \t]*(?P<evidence>[^;\r\n]*);[ \t]*'
    r'Aceite[ \t]*:[ \t]*(?P<acceptance>[^\r\n]*)$', re.I | re.M,
)
_MEASUREMENT_HEADERS = {
    'item': 'item', 'nº do item': 'item', 'código do item': 'item',
    'unidade': 'unit', 'unidade de medição': 'unit', 'unid.': 'unit', 'unidade de medida': 'unit',
    'evento': 'event', 'evento de medição': 'event', 'marco de medição': 'event',
    'evidência': 'evidence', 'evidência de medição': 'evidence',
    'comprovante': 'evidence', 'documento comprobatório': 'evidence',
    'aceite': 'acceptance', 'condição de aceite': 'acceptance', 'critério de aceite': 'acceptance',
}
_ACCEPTANCE_HEADERS = {key: value for key, value in _MEASUREMENT_HEADERS.items()
                       if value in ('item', 'evidence', 'acceptance')}
GPS_MEASUREMENT_FIELDS = {'unit': 'a unidade de medição', 'event': 'o evento de medição',
                          'evidence': 'a evidência de medição', 'acceptance': 'a condição de aceite'}
_PENDING_MEASUREMENT_VALUE = re.compile(
    r'(?:a (?:confirmar|definir|informar|preencher)|pendente|em aberto|'
    r'(?:(?:evidência|documento|comprovante|aceite) )?(?:ainda )?'
    r'não (?:apresentad[oa]|confirmad[oa]|definid[oa]|informad[oa]))', re.I,
)
_TABLE_RULE = re.compile(r':?-+:?')
_EMPHASIZED_HEADER = re.compile(r'(\*\*|__)([^*_]+)\1')
_FENCE = re.compile(r'^[ \t]*(`{3,}|~{3,})(.*)$')
_UNIT_GROUPS = (
    ('unidade','unidades','un','und'), ('lote','lotes'), ('hora','horas'), ('peça','peças'),
    ('caixa','caixas'), ('kit','kits'), ('conjunto','conjuntos'), ('turma','turmas'),
    ('relatório','relatórios'), ('evento','eventos'), ('serviço','serviços'), ('módulo','módulos'),
)
_METRIC_SYMBOLS = {
    'm2': 'm²', 'm^2': 'm²', 'm3': 'm³', 'm^3': 'm³',
    'cm2': 'cm²', 'cm^2': 'cm²', 'cm3': 'cm³', 'cm^3': 'cm³',
    'mm2': 'mm²', 'mm^2': 'mm²', 'mm3': 'mm³', 'mm^3': 'mm³',
    'l': 'L', 'ml': 'mL', 'lbs': 'lb',
}
_METRIC_NAMES = {
    'm': ('metro', 'metros'),
    'm²': ('metro quadrado', 'metros quadrados'),
    'm³': ('metro cúbico', 'metros cúbicos'),
    'kg': ('quilograma', 'quilogramas'),
    'g': ('grama', 'gramas'),
    'mg': ('miligrama', 'miligramas'),
    't': ('tonelada', 'toneladas'),
    'mm': ('milímetro', 'milímetros'),
    'mm²': ('milímetro quadrado', 'milímetros quadrados'),
    'mm³': ('milímetro cúbico', 'milímetros cúbicos'),
    'cm': ('centímetro', 'centímetros'),
    'cm²': ('centímetro quadrado', 'centímetros quadrados'),
    'cm³': ('centímetro cúbico', 'centímetros cúbicos'),
    'L': ('litro', 'litros'),
    'mL': ('mililitro', 'mililitros'),
    'lb': ('libra', 'libras'),
}


def _key(value):
    value = str(value).strip()
    if not _ITEM.fullmatch(value) or len(value) > 32:
        return None
    return int(value) if value.isdecimal() else value.casefold()


def _list(content, *names):
    selected = []
    for name in names:
        rows = content.get(name, [])
        if rows is None:
            continue
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise DocumentReview('gps_invalid_document')
        if rows:
            if selected and rows != selected:
                raise DocumentReview('gps_conflicting_fields')
            selected = rows
    return selected


def gps_sections(content):
    """Resolve the numbered ET sections in a revision-bound research export."""
    aliases = ('sections', 'collectedSections', 'collected_sections')
    representations = {}
    for name in aliases:
        rows = content.get(name)
        if isinstance(rows, dict):
            if any(not isinstance(value,dict) for value in rows.values()):
                raise DocumentReview('gps_invalid_document')
            rows = [{**row, 'number': row.get('number', row.get('sectionNumber', key)), 'section_key': key}
                    for key, row in rows.items()]
        if rows is None:
            continue
        representations[name] = rows
    for row in _list(representations, *aliases):
        explicit = str(row.get('number', row.get('sectionNumber', ''))).strip()
        code = row.get('section_key', row.get('id', row.get('sectionId')))
        number = _SECTION_NUMBERS.get(explicit,explicit)
        if isinstance(code,str) and code in _SECTION_NUMBERS:
            by_code = _SECTION_NUMBERS[code]
            if number and number != by_code and not number.startswith(f'{by_code}.'):
                raise DocumentReview('gps_conflicting_section')
            number = number or by_code
        if _SECTION.fullmatch(number):
            yield number,row


def canonical_gps_unit(value):
    unit = ' '.join(value.split())
    if unit in _METRIC_SYMBOLS:
        return _METRIC_SYMBOLS[unit]
    name = unit.casefold()
    for symbol, forms in _METRIC_NAMES.items():
        if name in forms:
            return symbol
    return next((forms[0] for forms in _UNIT_GROUPS if name in forms), unit)


def _table_cells(line):
    line = line.strip()
    if '|' not in line or line.startswith('>'):
        return []
    return [cell.strip() for cell in re.split(r'(?<!\\)\|', line.removeprefix('|').removesuffix('|'))]


def gps_evidence_lines(text):
    """Preserve the positions and text of lines outside fenced examples."""
    fence = None
    for line in text.split('\n'):
        line = line.removesuffix('\r')
        if marker := _FENCE.fullmatch(line):
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            yield ''
        else:
            yield line if fence is None else ''


def _table_rows(lines, labels):
    """Yield rows from tables that identify each required document field once."""
    required = set(labels.values())
    columns, table_header = None, None
    for index, line in enumerate(lines):
        cells = _table_cells(line)
        if not cells:
            columns = None
            continue
        header = []
        for cell in cells:
            marked = _EMPHASIZED_HEADER.fullmatch(cell)
            label = marked[2] if marked else cell
            header.append(labels.get(' '.join(label.casefold().split())))
        named = [field for field in header if field is not None]
        separator = _table_cells(lines[index+1]) if index+1 < len(lines) else []
        if len(separator) == len(cells) and all(_TABLE_RULE.fullmatch(cell) for cell in separator):
            columns = header if set(named) == required and len(named) == len(required) else None
            table_header = line
            continue
        if columns is None or len(cells) != len(columns):
            columns = None
            continue
        if all(_TABLE_RULE.fullmatch(cell) for cell in cells):
            continue
        fields = {name: cell for name, cell in zip(columns, cells, strict=True) if name is not None}
        yield index, fields, table_header


def _acceptance_table_rows(lines):
    for index, values, header in _table_rows(lines, _ACCEPTANCE_HEADERS):
        recognized = {field for cell in _table_cells(header)
                      if (field := _MEASUREMENT_HEADERS.get(' '.join(cell.strip('*_').casefold().split())))}
        if recognized == set(_ACCEPTANCE_HEADERS.values()):
            yield values, lines[index]


def _scope_table_rows(lines):
    for index, values, heading in _table_rows(lines, _SCOPE_HEADERS):
        if values['service']:
            yield index, values, heading


def gps_measurement_records(text):
    lines = list(gps_evidence_lines(text))
    table = {index: values for index, values, _ in _table_rows(lines, _MEASUREMENT_HEADERS)}
    for position, line in enumerate(lines):
        match = _MEASUREMENT.fullmatch(line)
        values = match.groupdict() if match else table.get(position)
        if values is not None:
            yield values, line


def measurement_value_pending(value):
    normalized = (value or '').rstrip('.').strip()
    return normalized in ('', '-', '–', '—') or _PENDING_MEASUREMENT_VALUE.fullmatch(normalized) is not None


def confirmed_gps_unit(value):
    if not isinstance(value, str):
        return None
    unit = canonical_gps_unit(value)
    return unit if len(unit) <= 80 and not measurement_value_pending(unit) else None


def _execution_scope(content, source):
    options = {'location': {}, 'period': {}}
    for ref, section in gps_sections(content):
        rule = _EXECUTION_SCOPE.get(ref.split('.')[0])
        text = section.get('content')
        if rule is None or not isinstance(text, str) or section.get('status') not in (None, 'complete', 'approved', 'published'):
            continue
        role, pattern = rule
        for line in gps_evidence_lines(text):
            match = pattern.fullmatch(line)
            if match is None:
                continue
            value = ' '.join(match['text'].split()).rstrip('.')
            if len(value) <= 350:
                options[role].setdefault(value, SourceEvidence(value, line, source, ref))
    confirmed, reviews = {}, {}
    for role, values in options.items():
        present = [evidence for value, evidence in values.items() if not measurement_value_pending(value)]
        if len(values) == len(present) == 1:
            confirmed[role] = present[0]
        else:
            code = 'conflict' if len(present) > 1 else 'pending' if values else 'missing'
            reviews[role] = {'code': code, 'references': list(values.values())}
    return confirmed, reviews


def gps_execution_scope(content, source):
    """Read the explicit place and execution period from their own ET sections."""
    confirmed, _ = _execution_scope(content, source)
    return confirmed


def et_activity_items(content, source):
    """Identify explicit item, amount and unit spans in section 6."""
    items = {}
    for number, section in gps_sections(content):
        if number.split('.')[0] != '6' or section.get('status') not in (None,'complete','approved','published'):
            continue
        text = section.get('content')
        if not isinstance(text,str):
            continue
        lines = list(gps_evidence_lines(text))
        table_rows = {index: values for index, values, _ in _scope_table_rows(lines)}
        for index, line in enumerate(lines):
            match = _ET_ITEM.fullmatch(line)
            values = match.groupdict() if match else table_rows.get(index)
            if values is None:
                continue
            item = _key(values['item'])
            if not item:
                continue
            if item in items:
                raise DocumentReview('gps_pair_conflicting_et_scope')
            items[item] = {
                'service': SourceEvidence(values['service'].strip(),line,source,number),
                'quantity': SourceEvidence(values['amount'].strip(),line,source,number),
                'unit': SourceEvidence(canonical_gps_unit(values['unit']),line,source,number),
            }
    return items


def _item_quantity(row):
    values = [row[key] for key in ('quantity','estimatedQuantity','estimated_quantity') if key in row]
    if not values:
        return read_quantity(None)
    if any(len(str(value)) > 80 for value in values):
        if len(values) > 1:
            raise DocumentReview('gps_conflicting_fields')
        return read_quantity(None)
    readings = [read_quantity(value) for value in values]
    first = readings[0]
    if any((value.status,value.value) != (first.status,first.value) or (
        value.value is None and value.raw != first.raw
    ) for value in readings[1:]):
        raise DocumentReview('gps_conflicting_fields')
    return first


def gps_ppu_rows(content):
    return _list(content,'ppu_items','ppuItems','collectedPPUItems','collected_ppu_items')


def _formatted_quantity(quantity, raw_unit):
    unit = confirmed_gps_unit(raw_unit)
    if quantity.value is None or unit is None:
        return None
    value = quantity.value or Decimal(0)
    if abs(value.adjusted())>25:
        return None
    amount = format(value,'f')
    if '.' in amount:
        amount = amount.rstrip('0').rstrip('.')
    amount = amount.replace('.',',')
    label = quantity_label(Decimal(amount.replace(',','.')),unit)
    return amount,label[len(amount)+1:]


def _item_fields(content, source):
    items = {}
    for row in gps_ppu_rows(content):
        names = [_key(row[name]) for name in ('itemNumber', 'item_number') if name in row]
        if len(set(names)) > 1:
            raise DocumentReview('gps_conflicting_fields')
        item = names[0] if names else None
        if item is None or item == 0:
            continue
        if item in items:
            raise DocumentReview('gps_duplicate_item')
        items[item] = fields = {}
        quantity = _item_quantity(row)
        raw_unit = row.get('unit')
        if labels := _formatted_quantity(quantity,raw_unit):
            amount, unit = labels
            fields.update(quantity=SourceEvidence(amount,str(quantity.raw),source,f'Item {item} / quantidade'),
                          unit=SourceEvidence(unit,raw_unit,source,f'Item {item} / unidade'))
        elif unit := confirmed_gps_unit(raw_unit):
            fields['unit'] = SourceEvidence(unit, raw_unit, source, f'Item {item} / unidade')
    return items


def _measurement_acceptance(criteria, unit, source):
    if len(criteria) != 1 or unit is None:
        return None
    values, quote, number = criteria[0]
    fields = {key: ' '.join(value.split()) for key, value in values.items() if key != 'item'}
    if (any(measurement_value_pending(value) for value in fields.values()) or
            canonical_gps_unit(fields['unit']) != canonical_gps_unit(unit.text)):
        return None
    value = f'{fields["evidence"].rstrip(".")}, com {fields["acceptance"].rstrip(".")}'
    return SourceEvidence(value, quote, source, number) if len(value) <= 850 else None


def _measurement_review(criteria, unit, source):
    refs = [{'source': source, 'ref': number} for number in dict.fromkeys(row[2] for row in criteria)]
    if len(criteria) > 1:
        return {'code': 'duplicate_measurement', 'criterion_count': len(criteria), 'references': refs}
    values, quote, ref = criteria[0]
    pending = [field for field in GPS_MEASUREMENT_FIELDS
               if measurement_value_pending(' '.join(values[field].split()))]
    criterion_unit = confirmed_gps_unit(values['unit'])
    if unit is not None and criterion_unit is not None and canonical_gps_unit(unit.text) != criterion_unit:
        criterion = SourceEvidence(' '.join(values['unit'].split()), quote, source, ref)
        return {'code': 'measurement_unit_conflict', 'pending_fields': pending, 'references': refs,
                'units': {'scope': asdict(unit), 'criterion': asdict(criterion)}}
    if pending:
        return {'code': 'incomplete_measurement', 'pending_fields': pending, 'references': refs}
    return None


def _measurement_spans(values, quote, source, number, *, omit=()):
    return {name: SourceEvidence(' '.join(values[name].split()), quote, source, number)
            for name in GPS_MEASUREMENT_FIELDS if name not in omit}


def format_gps_measurement_fields(fields):
    names = [GPS_MEASUREMENT_FIELDS[field] for field in fields]
    return ', '.join(names[:-1]) + ' e ' + names[-1] if len(names) > 1 else ''.join(names)


def _sections(content, source, items, *, has_et_scope=False, describe_measurement_review=False,
              include_clauses=True):
    seen, clauses, acceptance, measurements, acceptance_tables = {}, [], {}, {}, {}
    for number,row in gps_sections(content):
        text = row.get('content')
        if not isinstance(text, str) or not text.strip():
            continue
        if row.get('status') not in (None, 'complete', 'approved', 'published'):
            continue
        if number in seen and seen[number] != text:
            raise DocumentReview('gps_conflicting_section')
        if number in seen:
            continue
        seen[number] = text
        if include_clauses:
            clauses.append(SourceEvidence(text, text, source, number))
            clauses.extend(SourceEvidence(quote, quote, source, ref)
                           for _, ref, quote in numbered_clauses(text))
        measurement_section = number.split('.')[0] == '11'
        if has_et_scope and not measurement_section:
            continue
        lines = list(gps_evidence_lines(text))
        for line in lines:
            match = _ACCEPTANCE.fullmatch(line)
            if match is None:
                continue
            item = _key(match['item'])
            value = ' '.join(match['text'].split())
            if item in items and value and len(value) <= 850:
                by_value = acceptance.setdefault(item, {})
                by_value.setdefault(value, SourceEvidence(value, match['text'], source, number))
        if has_et_scope:
            for values, quote in _acceptance_table_rows(lines):
                item = _key(values['item'])
                if item in items:
                    acceptance_tables.setdefault(item, []).append((values, quote, number))
            for values,quote in gps_measurement_records(text):
                item = _key(values['item'])
                if item in items:
                    measurements.setdefault(item,[]).append((values,quote,number))
    for item, item_fields in items.items():
        criteria = measurements.get(item)
        tables = acceptance_tables.get(item)
        if tables:
            combined = (criteria or []) + tables
            if len(combined) > 1:
                if describe_measurement_review:
                    item_fields['measurement_review'] = _measurement_review(combined, item_fields.get('unit'), source)
                continue
            values, quote, number = tables[0]
            pending = [field for field in ('evidence', 'acceptance') if measurement_value_pending(values[field])]
            span = f"{values['evidence'].rstrip('.')}, com {values['acceptance'].rstrip('.')}"
            if not pending and len(span) <= 850:
                item_fields['acceptance'] = SourceEvidence(span, quote, source, number)
            elif pending and describe_measurement_review:
                item_fields['measurement_review'] = {'code': 'incomplete_measurement', 'pending_fields': pending,
                                                     'references': [{'source': source, 'ref': number}]}
            continue
        if criteria:
            unit = item_fields.get('unit')
            structured = _measurement_acceptance(criteria, unit, source)
            if structured is not None:
                item_fields['acceptance'] = structured
                if describe_measurement_review:
                    values, quote, number = criteria[0]
                    item_fields['measurement'] = _measurement_spans(values, quote, source, number)
            elif describe_measurement_review and (review := _measurement_review(criteria, unit, source)):
                item_fields['measurement_review'] = review
                if review['code'] == 'incomplete_measurement' and unit is not None:
                    values, quote, number = criteria[0]
                    if confirmed_gps_unit(values['unit']) == canonical_gps_unit(unit.text):
                        item_fields['partial_measurement'] = _measurement_spans(values, quote, source, number,
                                                                                omit=review['pending_fields'])
            continue
        candidates = acceptance.get(item, {})
        if len(candidates) == 1:
            span = next(iter(candidates.values()))
            if not measurement_value_pending(span.text):
                item_fields['acceptance'] = span
    return clause_fields(clauses) if include_clauses else {}


def _decimal_paths(value, path=()):
    if isinstance(value, Decimal):
        yield path
    elif isinstance(value, dict):
        for key in sorted(value):
            yield from _decimal_paths(value[key], (*path, key))
    elif isinstance(value, list):
        for index, entry in enumerate(value):
            yield from _decimal_paths(entry, (*path, index))


def gps_document_sha256(document):
    """Fingerprint a document while distinguishing decimal JSON numbers from text."""
    decimals = list(_decimal_paths(document))
    value = [document, decimals] if decimals else document
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return sha256(raw.encode()).hexdigest()


def select_gps_snapshot(payload, *, expected_id, expected_updated_at, source, allow_proposal=False,
                        expected_document_sha256=None):
    """Pin a snapshot without inferring which contract revision has legal precedence."""
    if isinstance(payload, dict):
        payload = payload.get('document', payload)
    if not isinstance(payload, dict) or not isinstance(payload.get('content'), dict):
        raise DocumentReview('gps_invalid_document')
    if not expected_id or not expected_updated_at or (
        payload.get('id'), payload.get('updated_at')
    ) != (expected_id, expected_updated_at):
        raise DocumentReview('gps_snapshot_mismatch')
    status = payload.get('status')
    valid_statuses = ('approved', 'published', 'draft', 'review') if allow_proposal else ('approved', 'published')
    if status not in valid_statuses:
        raise DocumentReview('gps_document_unapproved')
    if payload.get('document_type') not in _DOCUMENT_TYPES:
        raise DocumentReview('gps_invalid_document')
    snapshot = {'id': expected_id, 'updated_at': expected_updated_at, 'status': status, 'source': source}
    if expected_document_sha256 is not None:
        digest = gps_document_sha256(payload)
        if digest != expected_document_sha256:
            raise DocumentReview('gps_snapshot_mismatch')
        snapshot['document_sha256'] = digest
    return payload, snapshot


def bind_gps_contract(payload, *, expected_id, expected_updated_at, source, describe_measurement_review=False,
                      describe_execution_scope_review=False, expected_document_sha256=None):
    """Return conversational evidence from an explicitly approved snapshot."""
    payload, snapshot = select_gps_snapshot(payload, expected_id=expected_id,
                                           expected_updated_at=expected_updated_at, source=source,
                                           expected_document_sha256=expected_document_sha256)
    content = payload['content']
    is_et = payload['document_type'] in ('ET','especificacao_tecnica')
    anchors = et_activity_items(content,source) if is_et else {}
    items = {} if is_et else _item_fields(content,source)
    for item, spans in anchors.items():
        quantity,unit = spans['quantity'],spans['unit']
        items[item] = fields = {}
        if labels := _formatted_quantity(read_quantity(quantity.text),unit.text):
            amount, unit_text = labels
            fields.update(quantity=SourceEvidence(amount,quantity.quote,source,quantity.ref),
                          unit=SourceEvidence(unit_text,unit.quote,source,unit.ref))
        elif confirmed_gps_unit(unit.text) is not None:
            fields['unit'] = unit
    header = _sections(content, source, items, has_et_scope=is_et,
                       describe_measurement_review=describe_measurement_review)
    if is_et:
        scope, review = _execution_scope(content, source)
        for role, field in (('L', 'location'), ('D', 'period')):
            if field in scope:
                header[GPS_EXECUTION_FIELDS[role]] = scope[field]
            elif describe_execution_scope_review:
                issue = review[field]
                header.setdefault('execution_scope_review', {})[role] = {
                    **issue, 'references': [asdict(span) for span in issue['references']],
                }
    return (header, items, []), snapshot


def read_gps_export(path):
    with path.open('rb') as stream:
        raw = stream.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024:
        raise DocumentReview('gps_invalid_document')
    try:
        return json.loads(raw, parse_float=Decimal)
    except (ValueError, UnicodeError) as error:
        raise DocumentReview('gps_invalid_document') from error


def load_gps_contract(path, *, expected_id, expected_updated_at):
    return bind_gps_contract(read_gps_export(path), expected_id=expected_id,
                             expected_updated_at=expected_updated_at, source=str(path))

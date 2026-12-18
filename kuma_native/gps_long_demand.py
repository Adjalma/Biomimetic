"""Preserve long demand sources and draft auditable ET/PPU from explicit parcel rows."""
import re

from .contract_evaluation import inspect_answer
from .gps_context_plan import plan_gps_context
from .gps_contract import canonical_gps_unit, confirmed_gps_unit, gps_document_sha256
from .gps_ppu_draft import draft_gps_ppu
from .verified_quantities import read_quantity

INSTRUCTION = 'Leia os dados da demanda como fonte. Identifique as parcelas explícitas. Preserve descrição, quantidade e unidade.'
SCOPE = re.compile(r'^(?:Escopo informado pelo demandante|Itens da PPU|Entregas mensuráveis|Parcelas da demanda):\s*$', re.I)
ACCEPTANCE = re.compile(r'(?:^|(?<=[.!?])\s+)Use o critério de aceite de ([^.!?\n]+?)(?: por entrega)?[.!?]', re.I | re.M)
OBJECT = re.compile(r'^Preciso contratar ([^.!?\n]+)[.!?]', re.I)
EXECUTION = re.compile(r'^(?P<object>.+?) na (?P<location>[^,]+), em (?P<duration>.+)$', re.I)
SCOPE_LIMIT = re.compile(r'[^.!?\n]+?\b(?:integra(?:m)? cada entrega|fica(?:m)? fora do escopo)[.!?]', re.I)
SCOPE_UNIT = r'unidades?|turmas?|relatórios?|ensaios?|lotes?|visitas?|quilômetros?|metros quadrados|metros cúbicos|metros'
SCOPE_COUNTS = {word: count for count, words in enumerate((
    'um uma', 'dois duas', 'três tres', 'quatro', 'cinco', 'seis', 'sete', 'oito', 'nove', 'dez',
    'onze', 'doze', 'treze', 'catorze quatorze', 'quinze', 'dezesseis', 'dezessete', 'dezoito', 'dezenove', 'vinte',
), 1) for word in words.split()}
SCOPE_AMOUNT = rf"(?:\d+(?:,\d+)?|{'|'.join(SCOPE_COUNTS)})"
_NEXT_PARCEL = re.compile(rf'\s*(?:,\s*(?:e\s+)?|\be\s+)(?={SCOPE_AMOUNT}\s+(?:{SCOPE_UNIT})\s+)', re.I)
SPOKEN_PARCEL = re.compile(
    rf'(?:(?:serão|são)\s+|(?:executar|entregar|realizar)\s+)?(?P<amount>{SCOPE_AMOUNT})\s+'
    rf'(?P<unit>{SCOPE_UNIT})\s+(?:de\s+)?(?P<service>[^;|\r\n]+)', re.I)
ITEM_ACCEPTANCE = re.compile(r'^(?:item\s+)?(6\.\d+)\s*[:|]\s*(.+)$', re.I)


def _acceptance_by_item(answer, items):
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    expected = {item['id'] for item in items}
    matches = [ITEM_ACCEPTANCE.fullmatch(line) for line in lines]
    if len(lines) == 1 and not matches[0] and not re.match(r'^(?:item\s+)?6\.\d+\b', answer.strip(), re.I):
        criteria = dict.fromkeys(expected, lines[0])
    elif lines and all(matches):
        criteria = {match[1]: match[2] for match in matches}
        if len(criteria) != len(lines) or criteria.keys() != expected:
            return {}
    else:
        return {}
    criteria = {key: value.rstrip('. ') for key, value in criteria.items()}
    return criteria if all(value and ';' not in value and not inspect_answer('', value, '')['monetary_amount_detected']
                           for value in criteria.values()) else {}


def _interview_parcels(text):
    items, unresolved = [], []
    sentences = re.split(r'[.!?;\n]+', text)
    for quote in (part.strip() for sentence in sentences for part in _NEXT_PARCEL.split(sentence)):
        if not quote:
            continue
        row = SPOKEN_PARCEL.fullmatch(quote.rstrip('.!? '))
        # A second quantity or qualification needs a separate confirmation.
        if (not row or read_quantity(SCOPE_COUNTS.get(row['amount'].lower(), row['amount'])).value in (None, 0)
                or inspect_answer('', quote, '')['monetary_amount_detected']
                or re.search(rf'\be\s+{SCOPE_AMOUNT}\b|\b(?:exceto|opcional|até|aproximadamente|ou)\b',
                             row['service'], re.I)):
            unresolved.append({'quote': quote, 'reason': 'unparsed_parcel'})
            continue
        unit = canonical_gps_unit(row['unit'].lower())
        unit = {'unidade': 'UN', 'turma': 'TURMA', 'visitas': 'visita'}.get(unit, unit)
        amount = str(SCOPE_COUNTS.get(row['amount'].lower(), row['amount']))
        items.append({'id': f'6.{len(items)+1}', 'service': row['service'], 'amount': amount,
                      'unit': unit, 'quote': quote})
    return items, unresolved


def draft_long_demand(text, *, contract, context, count, confirmed_sections, confirmed_scope=None):
    """Read the declared parcel list, with every source span and unparsed line accounted for."""
    parts = plan_gps_context(instruction=INSTRUCTION, task='Conferir demanda de ET e PPU', source='pedido do demandante',
                             text=text, context=context, output_tokens=384, count=count)
    spans = [{k: part[k] for k in ('start_byte', 'end_byte', 'input_tokens')} for part in parts]
    block_source = {'context': context, 'output_tokens': 384, 'parts': spans}
    evidence = text.encode('utf-8')
    lead_parts, items, unresolved = [], [], []
    in_scope = False
    offset = 0
    pending_line = b''
    for part in spans:
        fragment = evidence[part['start_byte']:part['end_byte']]
        lines = (pending_line + fragment).split(b'\n')
        pending_line = lines.pop() if part['end_byte'] < len(evidence) else b''
        for raw in lines:
            line = raw.decode('utf-8').strip()
            start = offset
            offset += len(raw) + 1
            if SCOPE.fullmatch(line):
                if in_scope:
                    unresolved.append({'quote': line, 'start_byte': start, 'reason': 'multiple_parcel_lists'})
                in_scope = True
                continue
            if not in_scope:
                lead_parts.append(line)
                continue
            if not line:
                continue
            fields = [field.strip() for field in line.split('|')]
            inspection = inspect_answer('', line, '')
            if (len(fields) != 3 or not fields[0] or ';' in fields[0] or inspection['monetary_amount_detected']
                    or inspection['price_column_detected']):
                unresolved.append({'quote': line, 'start_byte': start, 'reason': 'unparsed_parcel'})
                continue
            service, amount, raw_unit = fields
            unit = confirmed_gps_unit(raw_unit)
            if not unit or ';' in raw_unit or len(amount) > 80 or read_quantity(amount).value is None:
                unresolved.append({'quote': line, 'start_byte': start, 'reason': 'unconfirmed_quantity_or_unit'})
                continue
            items.append({'id': f'6.{len(items) + 1}', 'service': service, 'amount': amount, 'unit': raw_unit,
                          'quote': line, 'start_byte': start, 'end_byte': start + len(raw)})
    if not in_scope and confirmed_scope:
        items, unresolved = _interview_parcels(confirmed_scope)
    if not items or (not in_scope and not confirmed_scope) or (confirmed_scope and unresolved):
        return {'status': 'pending', 'plan': block_source, 'pending': ['declared_parcel_list'], 'unresolved': unresolved,
                'et': None, 'ppu': None, 'parcels': items, 'evidence': {}}
    lead = '\n'.join(lead_parts)
    sections = {number: value for number, value in confirmed_sections.items() if value.strip()}
    section_sources = {number: {'source': 'entrevista confirmada', 'quote': value} for number, value in sections.items()}
    if match := OBJECT.match(lead):
        if details := EXECUTION.fullmatch(match[1]):
            for number, field in [('2', 'object'), ('5', 'location'), ('9', 'duration')]:
                if number not in sections:
                    sections[number] = details[field]
                    section_sources[number] = {'source': 'pedido', 'quote': match[0]}
    limits = [m[0].strip() for m in SCOPE_LIMIT.finditer(lead)]
    sections['6'] = '\n'.join([*(f"Item {row['id']}: Serviço: {row['service']}; Unidade: {row['unit']}; Quantidade: {row['amount']}"
                             for row in items), *limits])
    section_sources['6'] = {'source': 'entrevista confirmada' if confirmed_scope and not in_scope else 'pedido',
                            'parcel_ids': [row['id'] for row in items], 'limits': limits}
    accepted = list(ACCEPTANCE.finditer(lead))
    answer = confirmed_sections.get('11', '').strip()
    criteria = _acceptance_by_item(answer or (accepted[0][1] if len(accepted) == 1 else ''), items)
    sections.pop('11', None)
    section_sources.pop('11', None)
    if criteria:
        sections['11'] = '\n'.join(f"Medição do item {row['id']} da PPU: Unidade: {row['unit']}; Evento: entrega; "
                                   f"Evidência: {criteria[row['id']]}; Aceite: conferência de {criteria[row['id']]}."
                                   for row in items)
        section_sources['11'] = {'source': 'entrevista confirmada' if answer else 'pedido',
                                 'quote': answer or accepted[0][0].strip()}
    for number, value in tuple(sections.items()):
        inspection = inspect_answer('', value, '')
        if inspection['monetary_amount_detected'] or inspection['price_column_detected']:
            del sections[number]
            section_sources.pop(number)
    pending = [str(number) for number in range(1, 14) if str(number) not in sections]
    revision = gps_document_sha256({'request': text, 'confirmed_sections': confirmed_sections, 'contract': contract,
                                    **({'confirmed_scope': confirmed_scope} if confirmed_scope else {})})
    et = {'id': f'et-{revision[:16]}', 'updated_at': revision, 'document_type': 'ET', 'status': 'draft',
          'content': {'contract_number': contract, 'sections': [
              {'number': str(i), 'status': 'draft' if str(i) in sections else 'pending', 'content': sections.get(str(i), '')}
              for i in range(1, 14)]}}
    ppu = None
    if not unresolved and '6' in sections:
        # A technical preview uses a local working copy and returns a draft only.
        working = {**et, 'status': 'approved', 'content': {**et['content'], 'sections': [
            {**row, 'status': 'complete'} for row in et['content']['sections'] if row['status'] == 'draft']}}
        version = {'expected_id': working['id'], 'expected_updated_at': revision,
                   'expected_document_sha256': gps_document_sha256(working), 'source': 'minuta técnica'}
        ppu = draft_gps_ppu(working, et_version=version, ppu_id=f'ppu-{revision[:16]}', ppu_updated_at=revision)
        units = {row['id']: row['unit'] for row in items}
        for row in ppu['document']['content']['ppu_items']:
            if row['unit'] is not None:
                row['unit'] = units[row['itemNumber']]
        ppu['source_et'] = {'id': et['id'], 'updated_at': revision, 'status': 'draft',
                            'source': 'minuta técnica', 'document_sha256': gps_document_sha256(et)}
    return {'status': 'pending' if pending or unresolved or ppu is None or ppu['pending'] else 'draft',
            'plan': block_source, 'pending': pending, 'et': et, 'ppu': ppu, 'parcels': items,
            'evidence': section_sources, 'unresolved': unresolved}

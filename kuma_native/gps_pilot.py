"""Share loaded inference weights while keeping each GPS request revision-scoped."""
from copy import copy
from dataclasses import asdict
from decimal import localcontext
import re

from .contract_conversation import asks_execution_status, review_response, verified_scope_reply
from .contract_clauses import verified_clause_excerpt
from .contract_intent import (mentions_quantity_item_range, requested_quantity_sources, requested_quantity_units,
                              requested_et_scope_with_term, requests_commercial_value, requests_quantity_sum)
from .document_evidence import DocumentReview
from .gps_contract import (GPS_EXECUTION_FIELDS, _key, bind_gps_contract, canonical_gps_unit,
                           format_gps_measurement_fields, gps_document_sha256)
from .gps_et_section_question import answer_et_section, answer_et_section_followup
from .verified_quantities import quantity_label, read_quantity


_SHA256 = re.compile(r'[a-f0-9]{64}')
_SCOPE_LABELS = {'L': ('o local de execução', '5'), 'D': ('o prazo de execução', '9')}
_QUANTITY_DOCUMENTS = {'ET': 'ET', 'especificacao_tecnica': 'ET', 'PPU': 'PPU', 'planilha_precos': 'PPU'}
_QUANTITY_BASES = {'ET': ('et_scope', 'A ET prevê'), 'PPU': ('ppu_proposal', 'A PPU propõe')}


def _followup_items(followup, available):
    rows = followup.get('items')
    if not isinstance(rows, list) or not 2 <= len(rows) <= len(available) or 'item' in followup:
        return ()
    if any(not isinstance(item, str) or len(item) > 32 for item in rows):
        return ()
    if sum(len(item.encode()) + 1 for item in rows) > 512:
        return ()
    items = tuple(_key(item) for item in rows)
    return items if len(set(items)) == len(items) and all(item in available for item in items) else ()


def _explain_review(result, item, available):
    fields_for_item = available.get(item, {})
    review = fields_for_item.get('measurement_review')
    if result.get('reason') != 'evidence_missing' or not review:
        return False
    references = [entry['ref'] for entry in review['references']]
    if review['code'] == 'duplicate_measurement':
        location = (f'na seção {references[0]}' if len(references) == 1 else
                    f"nas seções {', '.join(references[:-1])} e {references[-1]}")
        result['answer'] = (f"Há {review['criterion_count']} critérios de medição para o item {item} {location} da ET. "
                            'Confirme qual deles vale para o aceite.')
    elif review['code'] == 'measurement_unit_conflict':
        scope, criterion = (review['units'][role] for role in ('scope', 'criterion'))
        result['answer'] = (f"Para o item {item}, a seção {scope['ref']} da ET usa “{scope['text']}” e o critério da "
                            f"seção {criterion['ref']} usa “{criterion['text']}”. Confirme a unidade aplicável ao aceite.")
        if review['pending_fields']:
            fields = format_gps_measurement_fields(review['pending_fields'])
            result['answer'] += f" Também confirme {fields} na seção {criterion['ref']} da ET."
    else:
        fields = format_gps_measurement_fields(review['pending_fields'])
        result['answer'] = f'Para o item {item}, confirme {fields} na seção {references[0]} da ET.'
        if result.get('route') == 'IM' and (partial := fields_for_item.get('partial_measurement')):
            descriptions = {'unit': 'unidade', 'event': 'evento', 'evidence': 'evidência prevista',
                            'acceptance': 'condição de aceite'}
            confirmed = ', '.join(f'{descriptions[field]} “{span.text}”' for field, span in partial.items())
            result['answer'] = (f'A seção {references[0]} da ET registra para o item {item} {confirmed}. '
                                f"{result['answer']}")
            result.update(evidence={key: asdict(span) for key, span in partial.items()}, mode='verified_partial_excerpt')
    result['measurement_review'] = review
    return True


def _describe_measurement_reviews(result, chat):
    available = chat.parts[1]
    if result.get('route') in ('IA', 'IM'):
        item = chat.last_item
        if item is None and len(available) == 1:
            item = next(iter(available))
        _explain_review(result, item, available)
    elif result.get('route') in ('IA-list', 'IM-list') and result['status'] == 'review':
        answers, described = [], False
        for row in result['items']:
            if _explain_review(row, _key(row['item']), available):
                described = True
            if row['status'] == 'answered' or 'measurement_review' in row:
                answers.append(row['answer'])
            else:
                field = 'a evidência de aceite' if result['route'] == 'IA-list' else 'o critério de medição'
                answers.append(f"Preciso confirmar {field} do item {row['item']}.")
        if described:
            result['answer'] = ' '.join(answers)


def _describe_execution_review(result, header):
    route = result.get('route')
    if result.get('reason') != 'evidence_missing' or route not in ('L', 'D', 'LD'):
        return
    reviews = header.get('execution_scope_review', {})
    relevant = {role: reviews[role] for role in route if role in reviews}
    if not relevant:
        return
    evidence, verified, pending = {}, [], []
    for role in route:
        label, section = _SCOPE_LABELS[role]
        issue = relevant.get(role)
        if issue is None:
            span = header[GPS_EXECUTION_FIELDS[role]]
            evidence[role] = asdict(span)
            verified.append(verified_scope_reply(role, span.text))
            continue
        refs = list(dict.fromkeys(span['ref'] for span in issue['references'])) or [section]
        location = f'na seção {refs[0]}' if len(refs) == 1 else f"nas seções {', '.join(refs[:-1])} e {refs[-1]}"
        if issue['code'] == 'conflict':
            pending.append(f'A ET apresenta registros divergentes sobre {label} {location}. Confirme a informação aplicável.')
        else:
            pending.append(f'Preciso confirmar {label} {location} da ET.')
    result['answer'] = ' '.join(verified + pending)
    result['execution_scope_review'] = relevant
    if evidence:
        result.update(evidence=evidence, mode='verified_partial_excerpt')


def _answer_scope_with_term(header, scope):
    route = scope + 'V'
    confirmed, evidence = [], {}
    pending = review_response('evidence_missing', route=scope)
    _describe_execution_review(pending, header)
    if pending.get('execution_scope_review'):
        confirmed.append(pending['answer'])
        evidence.update(pending.get('evidence', {}))
    else:
        for role in scope:
            span = header[GPS_EXECUTION_FIELDS[role]]
            confirmed.append(verified_scope_reply(role, span.text))
            evidence[role] = asdict(span)
    term = header.get('term')
    if term is None:
        confirmed.append('Preciso confirmar a vigência na cláusula contratual aplicável.')
    else:
        confirmed.append(verified_clause_excerpt({'V': term.text}))
        evidence['V'] = asdict(term)
    if len(evidence) == len(route):
        return {'status': 'answered', 'answer': ' '.join(confirmed), 'route': route,
                'mode': 'verified_excerpt', 'evidence': evidence}
    result = {**pending, 'route': route, 'answer': ' '.join(confirmed)}
    if evidence:
        result.update(evidence=evidence, mode='verified_partial_excerpt')
    return result


def _describe_named_quantity(response, source, item):
    if response.get('route') != 'IQ' or response['status'] != 'answered':
        return
    basis, label = _QUANTITY_BASES[source]
    evidence = response['evidence']
    item_label = f' para o item {item}' if item is not None else ''
    response.update(quantity_basis=basis,
                    answer=f"{label} {evidence['quantity']['text']} {evidence['unit']['text']}{item_label}.")


def _describe_quantity_unit_review(response, requested_units, source):
    if response.get('route') != 'IQ' or response['status'] != 'answered':
        return False
    evidence = response['evidence']
    recorded = canonical_gps_unit(evidence['unit']['text'])
    requested = requested_units - {recorded}
    if not requested:
        return False
    amount = evidence['quantity']['text']
    unit = evidence['unit']['text']
    instruction = ('Preciso da carga horária por turma para calcular o total de horas.'
                   if recorded == 'turma' and requested == {'hora'}
                   else 'Preciso da equivalência documentada para confirmar a quantidade na unidade solicitada.')
    label = _QUANTITY_BASES[source][1] if source else 'O documento prevê'
    item = f" para o item {response['item']}" if 'item' in response else ''
    response.update(status='review', reason='gps_quantity_unit_conversion_required',
                    mode='verified_partial_excerpt', redrafted=False,
                    answer=f'{label} {amount} {unit}{item}. {instruction}')
    return True


def _describe_quantity_units(response, question, source):
    requested = {canonical_gps_unit(unit) for unit in requested_quantity_units(question)}
    if not requested:
        return False
    if response.get('route') != 'IQ-list':
        _describe_quantity_unit_review(response, requested, source)
        return False
    rows = response['items']
    changed = [_describe_quantity_unit_review(row, requested, source) for row in rows]
    if not any(changed):
        return False
    snippets = [row['answer'] for row in rows if row['status'] == 'answered' or 'evidence' in row]
    snippets.extend(f"Preciso confirmar a quantidade do item {row['item']}." for row in rows
                    if row['status'] == 'review' and 'evidence' not in row)
    response.update(status='review', reason='some_items_require_review', answer=' '.join(snippets))
    return True


def _include_quantity_sum(response, question, source):
    if not requests_quantity_sum(question):
        return False
    if (response['status'] == 'answered' and response.get('route') in ('IQ', 'IQ-list')
            and mentions_quantity_item_range(question)):
        response.update(status='review', reason='gps_quantity_sum_needs_items',
                        answer='Para somar um intervalo, liste cada item que deve entrar no total.')
        return True
    if response.get('route') == 'IQ' and response['status'] == 'answered':
        response.update(status='review', reason='gps_quantity_sum_needs_items', mode='verified_partial_excerpt',
                        answer=f"{response['answer']} Para somar, indique os demais itens.")
        return True
    if response.get('route') != 'IQ-list' or response['status'] != 'answered':
        return False
    rows = response['items']
    items = [row['item'] for row in rows]
    if any(item.startswith(f'{parent}.') for item in items for parent in items):
        response.update(status='review', reason='gps_quantity_sum_overlapping_items',
                        answer=f"{response['answer']} Confirme se o item principal já inclui seus subitens antes de somá-los.")
        return True
    units = {canonical_gps_unit(row['evidence']['unit']['text']) for row in rows}
    if len(units) != 1:
        response.update(status='review', reason='gps_quantity_sum_unit_mismatch',
                        answer=f"{response['answer']} Preciso de uma equivalência documentada para somar essas unidades.")
        return True
    unit, = units
    amounts = [read_quantity(row['evidence']['quantity']['text'], 'pt-BR').value for row in rows]
    if any(amount is None for amount in amounts):
        response.update(status='review', reason='some_items_require_review',
                        answer=f"{response['answer']} Preciso confirmar os quantitativos antes de somar os itens.")
        return True
    with localcontext() as context:
        scale = max(-amount.as_tuple().exponent for amount in amounts)
        integer_digits = max(1, max(amount.adjusted() for amount in amounts) + 1)
        context.prec = integer_digits + scale + len(str(len(amounts)))
        total = quantity_label(sum(amounts), unit)
    response['quantity_total'] = {'text': total, 'items': items}
    description = {'ET': 'previsto na ET', 'PPU': 'proposto na PPU'}.get(source, 'previsto')
    response['answer'] += f' Somando esses itens, o total {description} é de {total}.'
    return False


class GpsPilot:
    def __init__(self, conversation, read_document):
        self.conversation = conversation
        self.read_document = read_document

    def answer(self, document_id, updated_at, question, *, followup=None, expected_document_sha256=None):
        if not all(isinstance(value, str) and value.strip() for value in (document_id, updated_at, question)):
            return review_response('gps_invalid_request')
        if expected_document_sha256 is not None and (
            not isinstance(expected_document_sha256, str) or not _SHA256.fullmatch(expected_document_sha256)
        ):
            return review_response('gps_invalid_request')
        if len(question.encode()) > 512:
            return review_response('unsupported_question_length')
        try:
            payload, source = self.read_document(document_id)
            parts, snapshot = bind_gps_contract(payload, expected_id=document_id,
                                                expected_updated_at=updated_at, source=source,
                                                describe_measurement_review=True,
                                                describe_execution_scope_review=True,
                                                expected_document_sha256=expected_document_sha256)
        except (OSError, ValueError) as error:
            reason = str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document'
            return review_response(reason)
        document = payload.get('document', payload)
        fingerprint = snapshot.get('document_sha256') or gps_document_sha256(document)
        snapshot['document_sha256'] = fingerprint
        if requests_commercial_value(question):
            reason = ('execution_evidence_required' if asks_execution_status(question)
                      else 'gps_commercial_evidence_required')
            return {**review_response(reason), 'document': snapshot}
        selected_section = answer_et_section_followup(document, source, question, snapshot, followup)
        if selected_section is not None:
            return {**selected_section, 'document': snapshot}
        if (section_answer := answer_et_section(document, source, question)) is not None:
            if section_answer.get('conflicting_references'):
                section_answer['followup'] = {'id': document_id, 'updated_at': updated_at,
                                              'document_sha256': fingerprint, 'section_question': question}
            return {**section_answer, 'document': snapshot}
        if document['document_type'] in ('ET', 'especificacao_tecnica'):
            scope_with_term = requested_et_scope_with_term(question)
            if scope_with_term:
                result = (review_response('execution_evidence_required') if asks_execution_status(question)
                          else _answer_scope_with_term(parts[0], scope_with_term))
                return {**result, 'document': snapshot}
        quantity_sources = requested_quantity_sources(question)
        selected_source = _QUANTITY_DOCUMENTS.get(document['document_type'])
        if quantity_sources - {selected_source} and not asks_execution_status(question):
            if len(quantity_sources) == 2:
                reason = 'gps_quantity_pair_required'
                answer = 'Para comparar os quantitativos, preciso das revisões da ET e da PPU na mesma auditoria.'
            else:
                source, = quantity_sources
                reason = 'gps_quantity_source_mismatch'
                answer = f'Para confirmar esse quantitativo, preciso consultar a revisão da {source}.'
            return {**review_response(reason), 'answer': answer, 'document': snapshot}
        chat = copy(self.conversation)
        chat.parts, chat.document_review, chat.last_item = parts, None, None
        chat.last_items = ()
        if isinstance(followup,dict) and all(followup.get(key)==snapshot[key]
                                              for key in ('id','updated_at','document_sha256')):
            item = _key(followup.get('item'))
            if 'items' in followup:
                chat.last_items = _followup_items(followup, parts[1])
            elif item in parts[1]:
                chat.last_item = item
        response = {**chat.answer(question), 'document': snapshot}
        if quantity_sources == {selected_source}:
            if response.get('route') == 'IQ-list':
                for row in response['items']:
                    _describe_named_quantity(row, selected_source, row['item'])
                if response['status'] == 'answered':
                    response['answer'] = ' '.join(row['answer'] for row in response['items'])
            else:
                _describe_named_quantity(response, selected_source, chat.last_item)
        if (_describe_quantity_units(response, question, selected_source)
                or _include_quantity_sum(response, question, selected_source)):
            chat.last_item, chat.last_items = None, ()
        if (response.get('reason') == 'item_not_found' and not parts[1]
                and document['document_type'] in ('ET', 'especificacao_tecnica')):
            response.update(reason='gps_et_scope_unavailable',
                            answer='Preciso de um item confirmado na seção 6 da ET para responder a essa pergunta.')
        _describe_measurement_reviews(response, chat)
        _describe_execution_review(response, parts[0])
        if chat.last_item is not None or chat.last_items:
            focus = {'item': str(chat.last_item)} if chat.last_item is not None else {'items': list(map(str, chat.last_items))}
            response['followup'] = {'id':document_id,'updated_at':updated_at,'document_sha256':fingerprint, **focus}
        return response

"""Compare explicit published quantities using verified values for both items."""

from decimal import Decimal
import re

from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_current_experiment import ITEM, OTHER_TOPIC
from tools.verify_kuma_public_payment_measurement_chat import (
    CLOSED_RECORD, DIRECT_HISTORY, DIRECT_PLAN, DIRECT_QUANTITY, PERIOD_RECORD, QUANTITY_QUESTION,
)


PAIR = re.compile(r'\bitens\s+(\d+)\s+(?:e|ou)\s+(\d+)\b', re.I)
PAIR_REQUEST = re.compile(r'\b(?:quantas?\s+unidades|quantitativ[oa]s?|quantidades?|mais\s+unidades|diferença\s+em\s+unidades)\b', re.I)
DIFFERENCE = re.compile(r'\b(?:diferença|unidades a mais)\b', re.I)
MOST = re.compile(r'\bqual\b.*\bmais\s+unidades\b', re.I)


def answer_published_comparison(chat, question, reply):
    """Apply the experiment to one historical record or two published quantities."""
    _, _, contrast = question.rpartition(', mas ')
    query = contrast or question
    record = PERIOD_RECORD.search(query)
    planned = DIRECT_PLAN.search(query)
    if reply['status'] == 'answered' and record and not planned and QUANTITY_QUESTION.search(query):
        if DIRECT_QUANTITY.search(query) and (DIRECT_HISTORY.search(query) or CLOSED_RECORD.search(query)):
            checked = review_response('execution_evidence_required')
            checked['answer'] = f'Para confirmar a quantidade efetivamente entregue, preciso consultar o registro de execução citado ({record[1].lower()}).'
            return checked
    if reply.get('reason') != 'ambiguous_item' or not planned or not PAIR_REQUEST.search(query):
        return reply
    if record or OTHER_TOPIC.search(query):
        return reply
    listed = PAIR.search(query)
    identifiers = tuple(dict.fromkeys((*ITEM.findall(query), *(listed.groups() if listed else ()))))
    if len(identifiers) != 2:
        return reply
    evidence = {}
    values = {}
    for identifier in identifiers:
        result = chat.answer(f'Qual é o quantitativo publicado para o item {identifier}?')
        spans = result.get('evidence', {})
        if result['status'] != 'answered' or result.get('route') != 'IQ' or not {'quantity', 'unit'} <= spans.keys():
            return review_response('evidence_missing')
        if spans['quantity']['ref'] != f'Item {identifier} / quantidade':
            return review_response('evidence_missing')
        evidence.update({f'item_{identifier}_{key}': span for key, span in spans.items()})
        values[identifier] = (spans['quantity']['text'], spans['unit']['text'])
    first, second = identifiers
    first_qty, first_unit = values[first]
    second_qty, second_unit = values[second]
    summary = f'O item {first} prevê {first_qty} {first_unit} e o item {second} prevê {second_qty} {second_unit}.'
    if DIFFERENCE.search(query) or MOST.search(query):
        if {first_unit, second_unit} - {'unidade', 'unidades'}:
            return review_response('ambiguous_question_scope')
        first_value, second_value = Decimal(first_qty.replace(',', '.')), Decimal(second_qty.replace(',', '.'))
        if DIFFERENCE.search(query):
            difference = abs(first_value - second_value)
            unit = 'unidade' if difference == 1 else 'unidades'
            amount = format(difference.normalize(), 'f').replace('.', ',')
            summary = f'A diferença é de {amount} {unit}. {summary}'
        elif first_value == second_value:
            summary = f'Os dois itens têm a mesma quantidade prevista. {summary}'
        else:
            greater = first if first_value > second_value else second
            summary = f'O item {greater} tem mais unidades previstas. {summary}'
    return {'status': 'answered', 'route': 'IQ-list', 'answer': summary, 'evidence': evidence}

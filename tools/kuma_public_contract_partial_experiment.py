"""Answer jointly requested published quantity and missing commercial price."""

import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_current_experiment import ITEM, MORE_ITEMS, PLANNED, QUANTITY, answer_current_or_quantity
from tools.kuma_public_contract_question_experiment import EXECUTED


PRICE = re.compile(r'\b(?:preço|valor unitário|valor total|quanto custa|custo)\b', re.I)
ACTUAL = re.compile(r'\b(?:entregues?|entregaram|recebidas?|receberam|medidas?|mediram|medição|pagaram|pago)\b', re.I)


def answer_partial_public_item(chat, question):
    joint = QUANTITY.search(question) and PRICE.search(question) and PLANNED.search(question)
    if not joint:
        return answer_current_or_quantity(chat, question)
    if ACTUAL.search(question) or EXECUTED.search(question) or asks_execution_status(question):
        return review_response('execution_evidence_required')
    items = set(ITEM.findall(question))
    if MORE_ITEMS.search(question) or len(items) != 1:
        return review_response('which_item')
    item, = items
    quantity = chat.answer(f'Qual é o quantitativo publicado para o item {item}?')
    evidence = quantity.get('evidence') or {}
    if quantity['status'] != 'answered' or quantity.get('route') != 'IQ' or not {'quantity', 'unit'} <= evidence.keys():
        return quantity if quantity['status'] != 'answered' else review_response('evidence_missing')
    return {**quantity, 'status': 'partial', 'reason': 'commercial_evidence_required',
            'answer': quantity['answer'] + ' Para confirmar o preço, preciso da fonte comercial desse item.'}

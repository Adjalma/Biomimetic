"""Retry explicit joint delivery location and deadline requests against both sources."""

import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_conversation import review_response
from kuma_native.contract_intent import refers_to_previous_item
from tools.kuma_public_contract_current_experiment import ITEM, QUANTITY
from tools.kuma_public_contract_partial_experiment import PRICE
from tools.kuma_public_contract_payment_window_experiment import answer_payment_window
from tools.kuma_public_contract_question_experiment import EXECUTED, PAYMENT
from tools.kuma_public_contract_topics_experiment import TIME
from tools.kuma_public_contract_validity_experiment import VALIDITY


PLACE = re.compile(r'^(?:onde|em (?:qual|que) (?:local|endereço)|qual (?:é )?(?:o )?(?:local|endereço))\b', re.I)
DELIVERY = re.compile(r'\b(?:entrego|entregamos|entregam|entregar|entrega|entregou|entregaram|'
                      r'entregues?|execução|executar)\b', re.I)
ACTUAL = re.compile(r'\b(?:entregou|entregaram|foi entregu[ea]|foram entregues|'
                    r'a entrega (?:ocorreu|aconteceu)|efetivamente|na prática|de fato|realmente)\b', re.I)
ELAPSED = re.compile(r'\b(?:quantos dias (?:se passaram|demorou)|quanto tempo (?:demorou|levou)|'
                     r'em quanto tempo (?:aconteceu|ocorreu))\b', re.I)
OTHER = re.compile(r'\b(?:aceite|ateste|garantia|recebimento (?:provisório|definitivo))\b', re.I)
CANONICAL = 'Qual é o endereço para a entrega e qual é o prazo de entrega estabelecido no contrato?'


def answer_delivery_scope(chat, question):
    text = ' '.join(question.split())
    if (chat.document_review or len(question.encode()) > 512 or not PLACE.search(text) or not DELIVERY.search(text)
            or not (TIME.search(text) or ELAPSED.search(text))):
        return answer_payment_window(chat, question)
    if asks_execution_status(text) or EXECUTED.search(text) or ACTUAL.search(text) or ELAPSED.search(text):
        return review_response('execution_evidence_required')
    if (any(pattern.search(text) for pattern in (ITEM, PRICE, QUANTITY, PAYMENT, VALIDITY, OTHER))
            or refers_to_previous_item(text) or text.count('?') > 1):
        return answer_payment_window(chat, question)
    initial = answer_payment_window(chat, question)
    if initial.get('route') == 'LD' and initial['status'] == 'answered':
        chat.last_item, chat.last_items = None, ()
        return initial
    if initial.get('reason') == 'execution_evidence_required':
        return initial
    chat.last_item, chat.last_items = None, ()
    return chat._make_reply(CANONICAL, 'LD', None, False)

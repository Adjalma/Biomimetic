"""Route explicit requests for the written payment deadline to its clause."""

import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_conversation import review_response
from kuma_native.contract_intent import explicit_contract_route, refers_to_previous_item
from tools.kuma_public_contract_current_experiment import ITEM, QUANTITY
from tools.kuma_public_contract_partial_experiment import PRICE
from tools.kuma_public_contract_price_scope_experiment import answer_price_scope
from tools.kuma_public_contract_question_experiment import EXECUTED


DEADLINE = re.compile(
    r'\b(?:prazo|intervalo|limite)(?:\s+máximo)?\s+(?:d[eo]\s+pagamento|para\s+(?:o\s+pagamento|pagar))\b',
    re.I,
)
WRITTEN = re.compile(r'\b(?:minuta|cláusula|termo de referência|contrato|edital)\b', re.I)
ACTUAL = re.compile(r'\b(?:foi|foram)\s+(?:pag[oa]s?|quitad[oa]s?|depositad[oa]s?)\b|'
                    r'\b(?:pagamento|depósito)\s+(?:já\s+)?(?:saiu|caiu)\b', re.I)
OTHER = re.compile(r'\b(?:pagamento em atraso|atraso|multa|juros|cronograma|ocorreu|na prática|realmente|'
                   r'local de execução|prazo de entrega|recebimento provisório)\b', re.I)
CANONICAL = 'Qual é o prazo para efetuar o pagamento previsto no contrato?'


def answer_payment_window(chat, question):
    text = ' '.join(question.split())
    if not DEADLINE.search(text) or not WRITTEN.search(text):
        return answer_price_scope(chat, question)
    if EXECUTED.search(text) or asks_execution_status(text) or ACTUAL.search(text):
        return review_response('execution_evidence_required')
    if (ITEM.search(text) or refers_to_previous_item(text) or PRICE.search(text)
            or QUANTITY.search(text) or OTHER.search(text) or text.count('?') > 1):
        return answer_price_scope(chat, question)
    intent = explicit_contract_route(text)
    if intent is None or intent.route != 'P':
        return answer_price_scope(chat, question)
    chat.last_item, chat.last_items = None, ()
    return chat.answer(CANONICAL)

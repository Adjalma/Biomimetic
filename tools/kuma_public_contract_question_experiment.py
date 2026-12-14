"""Experimental wording guards for public-contract questions."""

import re

from kuma_native.contract_conversation import review_response


EXECUTED = re.compile(
    r'\bpagamento\b[^.!?]{0,48}\b(?:foi|já foi)\s+(?:realizado|efetuado|processado|creditado|feito)\b|'
    r'\b(?:quantas?\s+(?:unidades|peças|caixas|lotes)|quanto)\b[^.!?]{0,72}\b'
    r'(?:efetivamente\s+)?(?:entregaram|receberam|foram entregues|foram recebidas)\b', re.I)
DEFINITIVE = re.compile(r'\b(?:recebimento|ateste|aceite|aceitação)\s+definitiv[oa]\b', re.I)
DUAL_PHASE = re.compile(r'\b(?:fase|etapa)\s+inicial\b|\bas duas etapas\b|\bprimeir[oa]\s+(?:medição|recebimento)\b', re.I)
PROVISIONAL = re.compile(r'\b(?:etapa|fase)\s+provisória\b|\brecebimento provisório\b', re.I)
PAYMENT = re.compile(r'\b(?:pagar|pagamento|liquidação|fatura)\b', re.I)


def answer_public_question(chat, question):
    if EXECUTED.search(question):
        return review_response('execution_evidence_required')
    if DEFINITIVE.search(question) and not PAYMENT.search(question):
        if DUAL_PHASE.search(question):
            return chat.answer('Como o documento distingue o recebimento provisório e o recebimento definitivo?')
        if PROVISIONAL.search(question):
            return chat.answer('Até quando pode ocorrer o ateste definitivo, contado de qual recebimento?')
    return chat.answer(question)

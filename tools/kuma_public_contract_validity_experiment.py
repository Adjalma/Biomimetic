"""Retry explicitly scoped contract-validity questions with existing evidence."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_question_experiment import answer_public_question


VALIDITY = re.compile(r'\b(?:vigência|vigente|duração contratual|período de validade)\b', re.I)
EXECUTION_TERM = re.compile(r'\b(?:prazo de execução|início da execução|entrega|entregar|início do serviço)\b', re.I)
ACTUAL_VALIDITY = re.compile(r'\b(?:ainda|já|hoje|neste momento|em vigor agora|foi prorrogad[oa]|'
                             r'foi assinad[oa]|acabou|terminou)\b', re.I)


def answer_with_validity(chat, question):
    validity = VALIDITY.search(question)
    if validity and ACTUAL_VALIDITY.search(question) and not EXECUTION_TERM.search(question):
        return review_response('execution_evidence_required')
    initial = answer_public_question(chat, question)
    if (initial.get('route') in ('LD', 'D', 'L', None) and validity and not EXECUTION_TERM.search(question)
            and initial.get('reason') != 'execution_evidence_required'):
        canonical = 'Qual duração foi indicada na minuta e qual é o marco inicial da vigência?'
        result = chat.answer(canonical)
        if result.get('route') == 'V':
            return result
    return initial

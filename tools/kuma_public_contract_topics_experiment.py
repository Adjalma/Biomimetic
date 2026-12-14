"""Keep explicit public-contract topics aligned with their evidence."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_validity_experiment import ACTUAL_VALIDITY, VALIDITY, answer_with_validity


DELIVERY = re.compile(r'\b(?:entregar|entrega|executad[oa]|execução)\b', re.I)
LOCATION = re.compile(r'\b(?:onde|endereço|local)\b', re.I)
TIME = re.compile(r'\b(?:prazo|quanto tempo|quantos dias|de que momento|de quando)\b', re.I)
STATUS = re.compile(r'\b(?:vence|terminou|assinad[oa])\b[^?]{0,65}\b(?:vigente|valendo agora|atual|hoje)\b', re.I)


def answer_public_topics(chat, question):
    result = answer_with_validity(chat, question)
    if STATUS.search(question):
        return review_response('execution_evidence_required')
    physical_scope = DELIVERY.search(question) and LOCATION.search(question) and TIME.search(question)
    if physical_scope and (result['status'] != 'answered' or result.get('route') != 'LD'):
        if result.get('reason') != 'execution_evidence_required':
            return chat._make_reply(question, 'LD', None, False)
    if (VALIDITY.search(question) and not ACTUAL_VALIDITY.search(question) and not physical_scope
            and result.get('route') != 'V' and result.get('reason') != 'execution_evidence_required'):
        return chat._make_reply(question, 'V', 'V', False)
    return result

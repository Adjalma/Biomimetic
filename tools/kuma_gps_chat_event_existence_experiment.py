"""Recognize questions about whether a recorded GPS event took place."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_gps_chat_inspection_experiment import EVENT, HYPOTHETICAL, route_inspection


EVENT_EXISTENCE = re.compile(
    rf'\b(?:houve|havia|teve|ocorreu)\s+(?:(?:uma?|algum[ao]?|a|o)\s+)?{EVENT}\b', re.I,
)
FORECAST = re.compile(
    r'\b(?:previst[oa]|programad[oa]|planejad[oa]|estimad[oa]|previsão|programação)\b', re.I,
)


def route_event_existence(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    if len(text.encode()) <= 512 and text.endswith('?'):
        question = HYPOTHETICAL.sub('', text)
        event = EVENT_EXISTENCE.search(question)
        if event:
            if FORECAST.search(question[event.end():]):
                return {'status': 'review', 'reason': 'schedule_evidence_required',
                        'answer': 'Para conferir se a etapa estava prevista, preciso da seção aplicável da ET '
                                  'ou do cronograma da revisão em questão.'}
            return review_response('execution_evidence_required')
    return route_inspection(state, message, current_et=current_et, approved=approved)

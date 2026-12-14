"""Clarify coordinated tutorial and drafting requests in the GPS prototype."""

import re

from tools.kuma_gps_chat_hold_experiment import FUTURE_CONDITION
from tools.kuma_gps_chat_intent_experiment import UNCERTAIN
from tools.kuma_gps_chat_mixed_experiment import CLAUSE, DRAFT_ORDER, GUIDE_REQUEST, route_mixed
from tools.verify_kuma_natural_et_ppu_journey import ET_NAME, PPU_NAME


COORDINATED_DRAFT = re.compile(
    rf'^(?:(?:agora|já)\s+)?(?:(?P<infinitive>montar|gerar|preparar|redigir|preencher|iniciar|abrir|criar)|'
    rf'preencha|elabore|rascunhe)\s+(?:a |uma )?(?:{ET_NAME}|{PPU_NAME})', re.I,
)
REQUEST_PREFIX = re.compile(r'^pode(?:ria)?\s+(?:me\s+)?', re.I)
DIRECT_DRAFT = re.compile(rf'(?:{ET_NAME}|{PPU_NAME})', re.I)
TUTORIAL_SCOPE = re.compile(r'\b(?:como|onde|quando|diferença entre|passo a passo)\b', re.I)
SEQUENCE_PREFIX = re.compile(r'^(?:em seguida|depois|na sequência)\s*,?\s+', re.I)


def route_coordinated(state, message, *, current_et=None, approved=None):
    result = route_mixed(state, message, current_et=current_et, approved=approved)
    text = ' '.join(message.split())
    if (len(text.encode()) > 512 or result['status'] not in ('guidance', 'review')
            or result.get('reason') not in (None, 'multiple_intents', 'intent_uncertain')):
        return result
    clauses = CLAUSE.split(text)
    for guidance, order in zip(clauses, clauses[1:]):
        if not GUIDE_REQUEST.search(guidance):
            continue
        order = SEQUENCE_PREFIX.sub('', order)
        coordinated = COORDINATED_DRAFT.match(order)
        shared_request = (coordinated and coordinated['infinitive'] and REQUEST_PREFIX.match(guidance)
                          and not TUTORIAL_SCOPE.search(guidance))
        direct_order = (DRAFT_ORDER.match(order) and DIRECT_DRAFT.search(order)) or (
            coordinated and not coordinated['infinitive']
        )
        if not (shared_request or direct_order):
            continue
        if FUTURE_CONDITION.search(order) or UNCERTAIN.search(order):
            return {'status': 'review', 'reason': 'awaiting_future_condition',
                    'answer': 'Posso orientar agora. Peça a minuta quando a condição for atendida.'}
        return {'status': 'review', 'reason': 'multiple_intents',
                'answer': 'Você quer começar pela orientação ou já quer iniciar uma minuta?'}
    return result

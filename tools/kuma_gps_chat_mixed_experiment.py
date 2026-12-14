"""Ask the user to choose an immediate action in mixed GPS chat requests."""

import re

from tools.kuma_gps_chat_evidence_experiment import route_with_evidence
from tools.verify_kuma_natural_et_ppu_journey import ET_NAME, PPU_NAME


CLAUSE = re.compile(r'(?:[.!?;]\s+|,?\s+(?:e\s+)?(?:em seguida|depois|na sequência)\s*,?\s+|\s+e\s+)', re.I)
GUIDE_REQUEST = re.compile(r'\b(?:explic\w*|expliqu\w*|orient\w*|ensin\w*|aprender|roteiro|passo a passo)\b', re.I)
DRAFT_ORDER = re.compile(
    r'^(?:(?:já|agora|por favor|depois|em seguida|na sequência)\s*,?\s+)*'
    r'(?:(?:quero que você\s+)?(?:gere|monte|prepare|faça|inicie|abra|crie|redija)|'
    r'pode\s+(?:gerar|montar|preparar|fazer|iniciar|abrir|criar|redigir))\b', re.I,
)


def route_mixed(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    result = route_with_evidence(state, message, current_et=current_et, approved=approved)
    # Leave approvals, deferrals, and requests for evidence to the earlier checks.
    if (len(text.encode()) > 512 or result['status'] not in ('review', 'guidance')
            or result.get('reason') not in (None, 'intent_uncertain')):
        return result
    clauses = CLAUSE.split(text)
    if any(GUIDE_REQUEST.search(clause) for clause in clauses) and any(
            DRAFT_ORDER.match(clause) and (re.search(ET_NAME, clause, re.I) or re.search(PPU_NAME, clause, re.I))
            for clause in clauses):
        return {'status': 'review', 'reason': 'multiple_intents',
                'answer': 'Você quer começar pela orientação ou já quer iniciar uma minuta?'}
    if result['status'] == 'review' and re.search(r'\bexpliqu\w*\b', text, re.I):
        guidance = route_with_evidence(state, re.sub(r'\bexplique\b', 'pode explicar', text, flags=re.I),
                                       current_et=current_et, approved=approved)
        if guidance['status'] == 'guidance':
            return guidance
    return result

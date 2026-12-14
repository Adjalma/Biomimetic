"""Require evidence for actual GPS events before offering tutorial guidance."""

import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_conversation import review_response
from tools.kuma_gps_chat_guidance_experiment import route_with_guidance


ACTUAL_EVENT = re.compile(
    r'\b(?:já (?:confirmou|validou|aprovou|assinou) o aceite|'
    r'(?:vistoria|medição|inspeção|aceite) (?:de ontem )?(?:ocorreu|aconteceu|foi concluíd[ao])|'
    r'(?:pagamento|crédito|depósito)\b[^.!?]{0,64}\b(?:foi feito|foi creditado|caiu|já saiu)|'
    r'(?:ppu|et|planilha|especificação)\b[^.!?]{0,38}\b(?:foi|chegou a ser|já está) '
    r'(?:aprovada|rejeitada|enviada|publicada|protocolada))\b', re.I,
)
MULTIPLE = re.compile(r'\b(?:e|depois)\s+(?:depois\s+)?(?:já\s+)?(?:gere|monte|prepare|faça|inicie|abra)\b', re.I)
EXPLAIN = re.compile(r'\b(?:explic\w*|orient\w*|ensin\w*|aprender|roteiro|passo a passo)\b', re.I)


def route_with_evidence(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    if len(text.encode()) <= 512:
        if MULTIPLE.search(text) and EXPLAIN.search(text):
            return {'status': 'review', 'reason': 'multiple_intents',
                    'answer': 'Você quer começar pela orientação ou já quer iniciar uma minuta?'}
        if text.endswith('?') and (asks_execution_status(text) or ACTUAL_EVENT.search(text)):
            return review_response('execution_evidence_required')
    return route_with_guidance(state, message, current_et=current_et, approved=approved)

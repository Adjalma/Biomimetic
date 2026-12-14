"""Resolve additional tutorial requests in the fictional GPS interview prototype."""

import re

from tools.kuma_gps_chat_hold_experiment import route_with_hold
from tools.verify_kuma_natural_et_ppu_journey import ET_NAME, PPU_NAME


TUTORIAL = re.compile(
    r'\b(?:instruções|como (?:deve ser|é que|é feita|se monta)|(?:pode|poderia) (?:me )?explicar|'
    r'orientações|quero aprender|em (?:qual|que) (?:seção|parte|campo|etapa)|onde (?:devo|eu))\b', re.I,
)
ACCEPTANCE = re.compile(r'\b(?:aceite|comprovação da medição|critério de medição)\b', re.I)
ET_REQUEST = re.compile(
    r'(?:por favor, )?(?:pode (?:iniciar|começar) a (?:elaboração|preparação|redação) d[ae] '
    r'(?:et|especificação técnica))(?: agora)?[.!?]?', re.I,
)
PPU_REQUEST = re.compile(
    r'(?:com base (?:nesta|na|nessa) (?:et|especificação técnica) aprovada, )'
    r'(?:monte|prepare|gere|faça|crie)(?: agora)? (?:a |uma )?'
    r'(?:ppu|planilha técnica|planilha de preços unitários)(?: agora)?(?:,? por favor)?[.!?]?', re.I,
)


def route_with_guidance(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    result = route_with_hold(state, message, current_et=current_et, approved=approved)
    if len(text.encode()) > 512 or result.get('reason') not in (None, 'intent_uncertain'):
        return result
    if result['status'] == 'review':
        if ET_REQUEST.fullmatch(text):
            return route_with_hold(state, 'Inicie a ET.', current_et=current_et, approved=approved)
        if PPU_REQUEST.fullmatch(text):
            return route_with_hold(state, 'Prepare a PPU agora.', current_et=current_et, approved=approved)
    if result['status'] not in ('review', 'guidance') or not TUTORIAL.search(text):
        return result
    if re.search(PPU_NAME, text, re.I):
        return {'status': 'guidance', 'answer': 'Na PPU técnica, copie os itens, as unidades e as quantidades '
                'da seção 6 da revisão aprovada da ET. Se algum desses dados estiver pendente, confira a ET '
                'antes de preparar a minuta.'}
    if re.search(ET_NAME, text, re.I):
        answer = 'Para montar a ET, reúna o escopo, o local de execução e o prazo com seu marco inicial. '
        if ACCEPTANCE.search(text):
            answer += 'Na seção 11, indique o critério de medição e a evidência exigida para o aceite de cada item.'
        else:
            answer += 'Defina também as atividades da seção 6 e os critérios de medição e aceite da seção 11.'
        return {'status': 'guidance', 'answer': answer}
    return result

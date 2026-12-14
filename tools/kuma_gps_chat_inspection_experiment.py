"""Distinguish inspection records from guidance about inspection requirements."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_gps_chat_mixed_experiment import route_mixed


EVENT = r'(?:vistoria|inspeção|medição|conferência|aceite)'
REFERENCE = r'(?: (?:d[aeo] (?:et|ppu|contrato)|do item [0-9]+(?:\.[0-9]+)*|técnic[oa]|de ontem)){0,3}'
COMPLETED = r'(?:aconteceu|ocorreu|foi (?:realizad[oa]|feita?|concluíd[oa]|registrad[oa]|assinad[oa]))'
EXECUTION = re.compile(rf'\b{EVENT}{REFERENCE}\s+(?:já\s+)?{COMPLETED}\b|'
                       rf'\b(?:já (?:fizeram|realizaram|registraram|concluíram) (?:a|o)|'
                       rf'(?:houve|teve) (?:alguma?|a|o)?)\s*{EVENT}{REFERENCE}\b', re.I)
HYPOTHETICAL = re.compile(r'^(?:se|caso|quando|considerando que)\b[^,]{1,150},', re.I)
INSTRUCTION = re.compile(r'\b(?:como (?:eu |a equipe )?(?:faço|fazer|devo fazer|registro|registrar|realizar)|'
                         r'como (?:se faz|deve ser (?:feita|realizada|registrada))|'
                         r'(?:qual|quais)\b[^.!?]{0,45}\b(?:procedimento|critérios?|evidências?|documentos?))\b', re.I)


def route_inspection(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    if len(text.encode()) > 512 or not text.endswith('?'):
        return route_mixed(state, message, current_et=current_et, approved=approved)
    question = HYPOTHETICAL.sub('', text)
    if EXECUTION.search(question):
        return review_response('execution_evidence_required')
    if re.search(rf'\b{EVENT}\b', question, re.I) and INSTRUCTION.search(question):
        return {'status': 'guidance', 'answer': 'Na ET, confira o escopo e o prazo, e consulte na seção 11 '
                'o critério de medição e a evidência exigida para o aceite do item. Registre a inspeção '
                'ou medição no documento de execução aplicável.'}
    return route_mixed(state, message, current_et=current_et, approved=approved)

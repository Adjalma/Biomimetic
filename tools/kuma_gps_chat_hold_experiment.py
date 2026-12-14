"""Require a new request when the GPS chat names a future execution condition."""

import re

from tools.kuma_gps_chat_intent_experiment import ET_COMMAND, PPU_COMMAND, route


FUTURE_CONDITION = re.compile(
    r'\b(?:amanhã|depois de amanhã|(?:na|no) pr[óo]xim[oa] \w+|'
    r'(?:na|no) (?:segunda|terça|quarta|quinta|sexta|sábado|domingo)(?:-feira)?|'
    r'depois d[aeo] (?:reunião|aprovação|confirmação|liberação|validação|almoço|expediente)|'
    r'caso (?:a |o |eu |você |seja |haja |tenham? )|sob condiç(?:ão|ões)|'
    r'assim que (?:a |o |eu |você |sair |houver )|quando (?:a |o |eu |você |houver |sair ))\b', re.I,
)
DIRECTIVE = re.compile(r'^(?:por favor, )?(?:inicie|comece|abra|monte|prepare|gere|faça|crie|'
                       r'pode (?:iniciar|começar|abrir|montar|preparar|gerar|fazer|criar)|'
                       r'vamos (?:iniciar|começar|montar|preparar|gerar|fazer|criar))\b', re.I)


def route_with_hold(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    # A precise immediate command may refer to an already-approved revision.
    # Deferred ET commands allow a free-text suffix and must pass this check too.
    if (len(text.encode()) <= 512 and FUTURE_CONDITION.search(text)
            and (DIRECTIVE.match(text) or ET_COMMAND.fullmatch(text) or PPU_COMMAND.fullmatch(text))):
        return {'status': 'review', 'reason': 'awaiting_future_condition',
                'answer': 'Vou aguardar. Quando chegar o momento ou a condição for atendida, '
                          'peça novamente para iniciar a etapa.'}
    return route(state, message, current_et=current_et, approved=approved)

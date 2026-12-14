"""Route tutorial and drafting requests in the fictional GPS chat experiment."""

import re

from tools.verify_kuma_journey_correction import respond
from tools.verify_kuma_natural_et_ppu_journey import ET_NAME, PENDING_AUTHORIZATION, PPU_NAME


POSTPONE = re.compile(
    r'\b(?:sem (?:começar|iniciar|gerar|montar|preparar)|não (?:gere|monte|prepare|inicie|comece|agora)|'
    r'aguarde|espere|por ora|por enquanto|fica para depois|deix[ae] (?:(?:a |uma )?ppu )?(?:para depois|quieta)|'
    r'quando (?:a fiscalização|o responsável|a equipe) \w+|somente se|mais tarde)\b', re.I,
)
EXAMPLE = re.compile(r'\b(?:exemplo de comando|roteiro de teste|só um exemplo|cite o comando)\b|[“”"]', re.I)
GUIDE = re.compile(
    r'\b(?:o que\b|quais?\b|onde\b|como (?:eu\b|se\b|preencher\b|fazer\b|funciona\b)|'
    r'roteiro\b|passo a passo\b|compreender\b|entender\b|me (?:explique|ensine)\b|'
    r'você explica\b|serve de base\b|por onde\b)', re.I,
)
PPU_COMMAND = re.compile(
    r'(?:(?:a revisão atual|a et) já foi aprovada\. )?(?:com a et aprovada, )?(?:por favor, )?(?:já )?'
    r'(?:pode (?:montar|preparar|gerar|fazer|criar)|monte|prepare|gere|faça|crie) '
    r'(?:agora )?(?:a |uma )?(?:ppu|planilha de preços unitários|planilha técnica)'
    r'(?: (?:agora|desta et já aprovada|com (?:a et (?:já )?aprovada|a revisão atual|os dados aprovados))){0,2}'
    r'(?:,? por favor)?[.!?]?', re.I,
)
ET_COMMAND = re.compile(
    r'(?:por favor, )?(?:inicie|comece|abra|monte|pode (?:iniciar|montar|abrir|começar)|vamos (?:montar|começar|iniciar)|'
    r'quero que você (?:inicie|monte|comece)|me ajud[ae] a (?:iniciar|montar|começar)) '
    r'(?:a |uma )?(?:entrevista d[ae] )?(?:et|especificação técnica)(?: [^.!?]{1,120})?[.!?]?', re.I,
)
UNCERTAIN = re.compile(
    r'\b(?:talvez|se (?:a |o |eu |você |for |tiver |houver )|ainda (?:vou|preciso)|pode ser que)\b', re.I,
)


def route(state, message, *, current_et=None, approved=None):
    text = ' '.join(message.split())
    has_et = bool(re.search(ET_NAME, text, re.I))
    has_ppu = bool(re.search(PPU_NAME, text, re.I))
    if len(text.encode()) > 512:
        return {'status': 'review', 'reason': 'intent_uncertain', 'answer': 'Qual etapa você quer tratar agora?'}
    if POSTPONE.search(text) or PENDING_AUTHORIZATION.search(text) or EXAMPLE.search(text):
        return {'status': 'review', 'reason': 'awaiting_explicit_request',
                'answer': 'Vou aguardar. Diga qual etapa quer iniciar quando estiver pronta.'}
    if not UNCERTAIN.search(text):
        if PPU_COMMAND.fullmatch(text):
            return respond(state, 'Prepare a PPU agora.', current_et=current_et, approved=approved,
                           explicit_actions=True)
        if not has_ppu and not GUIDE.search(text) and ET_COMMAND.fullmatch(text):
            return respond(state, 'Inicie a ET.', current_et=current_et, approved=approved, explicit_actions=True)
    if GUIDE.search(text):
        if has_ppu:
            return {'status': 'guidance', 'answer': 'Use os itens, as unidades e as quantidades da seção 6 '
                    'da ET aprovada para preparar a PPU técnica.'}
        if has_et:
            return {'status': 'guidance', 'answer': 'Para montar a ET, reúna o escopo, o local de execução, '
                    'o prazo com o evento inicial e os critérios de medição e aceite.'}
    return {'status': 'review', 'reason': 'intent_uncertain',
            'answer': 'Você quer orientação sobre o processo ou quer iniciar uma minuta?'}

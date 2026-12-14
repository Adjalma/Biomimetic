"""High-precision intent evidence for the reviewed GPS conversation."""
from dataclasses import dataclass
import re

from .contract_clauses import focus_receipt


_TERM = re.compile(
    r'\b(?:vigência|vínculo\s+contratual|validade\s+d[oa]\s+contrat[oa]|'
    r'(?:contrato|contratação|ajuste)\s+(?:(?:ainda\s+)?(?:está|segue|permanece)\s+)?vigente)\b|'
    r'^\s*(?:até quando |por quanto tempo )?(?:ainda )?(?:está|segue|permanece)\s+vigente'
    r'(?=\s*(?:[?!.]|$|até quando\b|por quanto tempo\b))', re.I,
)
_PAYMENT = re.compile(r'\b(?:pagamento|quitação|quitar|pagar)\b', re.I)
_LIQUIDATION = re.compile(r'\bliquida(?:da|do|ção)\b', re.I)
_REPASSE = re.compile(r'\b(?:repasse|desembolso)\b', re.I)
_WARRANTY = re.compile(r'\b(?:garantia|cobertura\s+(?:técnica|do\s+objeto))\b', re.I)
_INITIAL = re.compile(r'\b(?:aceite|recebimento|ateste)\s+(?:inicial|provisóri[oa])\b', re.I)
_FINAL = re.compile(r'\b(?:aceite|recebimento|ateste)\s+(?:final|definitiv[oa])\b', re.I)
_COMPARISON = re.compile(r'\b(?:compare|comparar|diferença|difere|diferem|amb[oa]s)\b', re.I)
_PRELIMINARY_PHASE = re.compile(r'\b(?:provisóri[oa]|inicial|preliminar)\b', re.I)
_DEFINITIVE_PHASE = re.compile(r'\b(?:definitiv[oa]|final)\b', re.I)
_ACCEPTANCE = re.compile(r'\baceite\b', re.I)
_CRITERION = re.compile(r'\b(?:critério|qual|como|evidência|comprovante)\b', re.I)
_GPS_LOCATION = re.compile(
    r'\b(?:qual (?:(?:é|será) )?(?:o )?local de execução|onde (?:o serviço (?:será|vai ser) executado|'
    r'será (?:executado|realizado|prestado) o serviço|ocorre a execução|vamos (?:trabalhar|atuar)|'
    r'a equipe (?:de [^?.!,]{1,40} )?deve se apresentar)|'
    r'em (?:qual|que) (?:sala|instalação|pavilhão|local|recinto|dependência|lugar) '
    r'(?:vamos (?:trabalhar|atuar)|será (?:prestado|executado) o serviço|'
    r'(?:a equipe|o serviço) (?:vai )?(?:trabalhar|atuar|ocorrer|ser executado)))\b', re.I,
)
_GPS_PERIOD = re.compile(
    r'\b(?:qual (?:(?:é|será) )?(?:o )?(?:prazo|período) de execução|'
    r'qual (?:(?:é|será) )?(?:a )?duração (?:(?:foi )?(?:prevista|estabelecida) )?(?:para a prestação|da execução)|'
    r'quantos dias (?:úteis |corridos )?(?:a partir|a contar) da ordem de serviço|'
    r'quanto tempo (?:há|haverá) para concluir|em quanto tempo o serviço (?:tem de|deve) ser concluído)\b', re.I,
)
_GPS_COMBINED_PERIOD = re.compile(
    r'\be (?:qual (?:(?:é|será) )?(?:o )?prazo|em quanto tempo deve terminar)\b', re.I,
)
_EXPLICIT_PAYMENT_WINDOW = re.compile(
    r'\b(?:qual|que)\s+(?:(?:é|será)\s+)?(?:o\s+)?(?:prazo|intervalo)\s+'
    r'(?:(?:máximo|limite)\s+)?para\s+(?:efetuar\s+o\s+pagamento|pagar|quitar)\b', re.I,
)
_ASK_TERM = re.compile(r'\b(?:(?:qual|informe|mostre|compare)\b[^?.!,]{0,36}\bvigência|'
                       r'vigência (?:contratual|d[oa] contrat[oa])\s*(?:[?.!,]|$))', re.I)
_GPS_REQUEST_START = re.compile(r'^\s*(?:qual|quais|onde|por quanto|em (?:qual|que|quanto)|quantos|até quando|'
                                r'diga|confirme|informe|quero|preciso|aponte|mostre|me passe)\b', re.I)
_GPS_LEADING_CONTEXT = re.compile(
    r'^\s*(?:sabendo que|considerando que|com (?:o |a )?(?:local|prazo|período|instalação|sala)\b|'
    r'durante (?:o |a )?(?:prazo|período|janela)\b)[^,?.]*,\s*', re.I,
)
_GPS_PERIOD_CONTEXT = re.compile(
    r'\b(?:durante|dentro d[eo]|ao longo d[eo]|no decorrer d[eo])\s+(?:(?:o|a)\s+)?'
    r'(?:prazo|período|janela|cronograma)\b[^,?.]*?(?=\s+e\s+(?:qual|quais|onde|quando|em|quanto|quantos|até)\b|[,?.]|$)',
    re.I,
)
_GPS_PROCEDURE_REQUEST = re.compile(
    r'^\s*(?:quem (?:pode |deve )?autoriza(?:r)? (?:a )?(?:troca|mudança|alteração) d[eo] local|'
    r'onde (?:arquivo|protocolo) (?:o |a )?(?:protocolo de |pedido de )?(?:contestação|recurso)|'
    r'(?:qual|que) (?:documento|formulário|papel) (?:eu |a equipe )?'
    r'(?:levo|leva|(?:devo|deve|preciso|precisa) levar) (?:ao|para o) local de execução)\b', re.I,
)
_OUTSIDE = re.compile(r'\b(?:minha\s+casa|meu\s+carro\s+particular|minhas\s+despesas\s+pessoais'
                       r'|orçamento\s+doméstico)\b', re.I)
_EXECUTION_DATE = re.compile(
    r'\b(?:depósito\b.{0,70}\bcaiu\b.{0,40}\b(?:ontem|na\s+semana\s+passada)'
    r'|em\s+qual\s+data\s+fizeram\s+o\s+depósito'
    r'|(?:já|quando)\s+(?:foi|foram)\s+(?:acionad[oa]s?|quitad[oa]s?|depositad[oa]s?)'
    r'|cheg(?:ou|aram)\b.{0,50}\b(?:ontem|(?:da|na)\s+semana\s+passada))\b', re.I,
)
_AFTER_PRELIMINARY = re.compile(
    r'^\s*(?:depois\s+d[oa]|após)\s+(?:(?:o|a)\s+)?'
    r'(?:(?:recebimento|conferência|aceite|etapa)\s+)?provisóri[oa]\b[^,]*,'
    r'[^?]*\bdefinitiv[oa]\b', re.I,
)
_SECOND_QUESTION = re.compile(r'\be\s+(?:qual|quais|quando|como|em\s+quantos|por\s+quanto)\b', re.I)
_CONTEXT = re.compile(r'\b(?:durante|enquanto|mesmo\s+com|mesmo\s+se)\b', re.I)
_QUANTITY_LIST = re.compile(
    r'\b(?:liste\s+(?:(?:as|os)\s+)?quantidades?|quantidades?\b.{0,100}\b(?:de\s+cada|por\s+item)'
    r'|quais\s+(?:são\s+)?(?:as\s+)?quantidades\b.{0,75}\bitens'
    r'|quant[oa]s?\b.{0,100}\b(?:cada\s+(?:um\s+dos\s+)?itens?|por\s+item))\b', re.I,
)
_PLANNED_QUANTITY = re.compile(
    r'\b(?:ppu|et|previst[oa]s?|propost[oa]s?|registrad[oa]s?|consta(?:m)?|prevê|propõe|exige)\b', re.I,
)
_QUANTITY_UNIT = (
    r'(?:lotes?|turmas?|unidades?|horas?|peças?|caixas?|'
    r'(?:metros?|centímetros?|milímetros?)\s+(?:quadrados?|cúbicos?)|metros?|centímetros?|milímetros?|'
    r'quilogramas?|gramas?|miligramas?|toneladas?|litros?|mililitros?|libras?|'
    r'(?:m|cm|mm)(?:\^?[23]|[²³])|mm|cm|m|kg|mg|g|t|ml|l|lbs?)'
)
_QUANTITY_SUM = re.compile(r'\b(?:som[ae]r?|somando|em\s+total|no\s+total)\b|'
                           r'\btotal\s+previsto\b[^?]{0,80}\bitens\b', re.I)
_QUANTITY_ITEM_RANGE = re.compile(
    r'\bit(?:em|ens)\s+(?:(?:n[.°º]|n[úu]mero|#)\.?\s*)?'
    r'[0-9][\w.]*(?:\s*(?:,|\be\b)\s*[0-9][\w.]*)*'
    r'\s*(?:[-–—]|\ba(?:o|té)?\b)\s*(?:o\s+)?[0-9]', re.I,
)
_REQUESTED_QUANTITY_UNIT = re.compile(
    rf'\bquant[oa]s?\s+(?P<counted>{_QUANTITY_UNIT})(?!\w)|'
    rf'\bem\s+(?P<converted>{_QUANTITY_UNIT})(?!\w)(?=\s*(?:[,.?!]|$|d[ao]s?\s+it(?:em|ens)\b))', re.I,
)
_QUANTITY_FOCUS = re.compile(rf'\b(?:quantitativos?|quantidades?|total\s+previsto)\b|'
                             rf'\bquant[oa]s?\b(?:\s+{_QUANTITY_UNIT}(?!\w)|.{{0,90}}\bitens?\b)', re.I)
_COMMERCIAL_VALUE = re.compile(
    r'\b(?:quanto\s+(?:custa|custará|vai\s+custar)|preço(?!s)|(?:valor|custo)\s+(?:total|unitário)|'
    r'valor\s+(?:d[eo]\s+item|da\s+fatura|da\s+nota))\b', re.I,
)
_QUANTITY_SOURCE = {
    'ET': re.compile(r'\b(?:(?:na|da|pela)\s+(?:ET|especificação técnica)|'
                     r'a\s+(?:ET|especificação técnica)\s+(?:prevê|exige|estabelece))\b', re.I),
    'PPU': re.compile(r'\b(?:(?:na|da|pela)\s+(?:PPU|planilha de preços(?: unitários)?)|'
                      r'a\s+(?:PPU|planilha de preços(?: unitários)?)\s+(?:prevê|propõe|apresenta))\b', re.I),
}
_QUANTITY_PAIR = re.compile(r'\bentre\s+(?:a\s+)?(?:ET\s+e\s+(?:a\s+)?PPU|PPU\s+e\s+(?:a\s+)?ET)\b', re.I)
_ITEM_ACCEPTANCE = re.compile(r'\b(?:critérios?|evidências?|comprovantes?)\s+d[eo]\s+aceite\b', re.I)
_ITEM_MEASUREMENT = re.compile(r'^\s*(?:como (?:será|serão|deve ser|devem ser|vai ser|vão ser) medid[oa]s?|'
                               r'(?:qual (?:é )?(?:o )?|quais (?:são )?(?:os )?)(?:critérios?|eventos?) de medição)\b', re.I)
_ITEM_GROUP_COUNT = {'dois': 2, 'três': 3, 'tres': 3, 'quatro': 4}
_ITEM_GROUP = re.compile(
    r'\b(?:[dn]?(?:esses|estes|aqueles)(?:\s+(?P<demonstrative>dois|três|tres|quatro|[2-9]))?'
    r'|[dn]?os\s+(?P<article>dois|três|tres|quatro|[2-9])|ambos\s+os)\s+itens\b', re.I,
)
_ITEM_REFERENCE = re.compile(
    r'\b(?:[dn]?(?:esse|este|aquele)\s+(?:mesmo\s+)?item|(?:o\s+)?mesmo\s+item|item\s+anterior|'
    r'[dn]?(?:essa|esta|aquela)\s+(?:mesma\s+)?linha|linha\s+anterior)\b', re.I,
)


@dataclass(frozen=True)
class ContractIntent:
    route: str | None = None
    review: str | None = None


def requests_item_quantities(question):
    return bool((_QUANTITY_LIST.search(question) or requests_quantity_sum(question)) and _PLANNED_QUANTITY.search(question)
                and not _SECOND_QUESTION.search(question))


def requests_quantity_sum(question):
    focus = gps_question_focus(question)
    return bool(_QUANTITY_SUM.search(focus) and _QUANTITY_FOCUS.search(focus) and not requests_commercial_value(focus))


def mentions_quantity_item_range(question):
    return _QUANTITY_ITEM_RANGE.search(gps_question_focus(question)) is not None


def requested_quantity_sources(question):
    """Find an explicit document in the request for a planned quantity."""
    focus = gps_question_focus(question)
    if focus.casefold().startswith(('se ', 'caso ', 'quando ')) and ',' in focus:
        focus = focus.split(',', 1)[1]
    if not _QUANTITY_FOCUS.search(focus) or requests_commercial_value(focus):
        return set()
    if _QUANTITY_PAIR.search(focus):
        return set(_QUANTITY_SOURCE)
    return {kind for kind, pattern in _QUANTITY_SOURCE.items() if pattern.search(focus)}


def requests_commercial_value(question):
    focus = gps_question_focus(question)
    if focus.casefold().startswith(('se ', 'caso ', 'quando ')) and ',' in focus:
        focus = focus.split(',', 1)[1]
    return _COMMERCIAL_VALUE.search(focus) is not None


def requested_quantity_units(question):
    return tuple(match['counted'] or match['converted']
                 for match in _REQUESTED_QUANTITY_UNIT.finditer(gps_question_focus(question)))


def requests_item_acceptance(question):
    return bool(_ITEM_ACCEPTANCE.search(question) and not _SECOND_QUESTION.search(question))


def requests_item_measurement(question):
    return bool(_ITEM_MEASUREMENT.search(gps_question_focus(question)))


def item_group_reference(question):
    """Return an explicit count, zero for an unnumbered group, or no group reference."""
    match = _ITEM_GROUP.search(question)
    if match is None:
        return None
    count = match['demonstrative'] or match['article']
    if count:
        return int(count) if count.isdecimal() else _ITEM_GROUP_COUNT[count.casefold()]
    return 2 if match[0].casefold().startswith('ambos') else 0


def refers_to_previous_item(question):
    return _ITEM_REFERENCE.search(gps_question_focus(question)) is not None


def _topics(question):
    payment = _PAYMENT.search(question) or _LIQUIDATION.search(question) and _REPASSE.search(question)
    return [route for route, applies in (('V', _TERM.search(question)), ('P', payment),
                                         ('G', _WARRANTY.search(question))) if applies]


def explicit_contract_route(question, *, item=None):
    """Guide a route only when the wording identifies a contractual subject."""
    if _OUTSIDE.search(question) and not re.search(r'\b(?:contrato|et|ppu|documento)\b', question, re.I):
        return ContractIntent(review='outside_contract_scope')
    execution = question.strip()
    if execution.casefold().startswith(('se ', 'caso ', 'quando ')) and ',' in execution:
        execution = execution.split(',', 1)[1]
    if _EXECUTION_DATE.search(execution):
        return ContractIntent(review='execution_evidence_required')
    topics = _topics(question)
    if len(topics) > 1 and not _SECOND_QUESTION.search(question):
        main = question.lstrip()
        if _CONTEXT.match(main) and ',' in main:
            main = main.split(',', 1)[1]
        primary = _topics(_CONTEXT.split(main, maxsplit=1)[0])
        if len(primary) == 1:
            topics = primary
    if len(topics) > 1:
        return ContractIntent(review='ambiguous_question_scope')
    initial, final = _INITIAL.search(question), _FINAL.search(question)
    if topics:
        # A receipt mention can be an antecedent of a payment question.
        if not initial and not final or topics == ['P'] and _PAYMENT.search(question):
            return ContractIntent(route=topics[0])
        return None
    if initial or final:
        if (_COMPARISON.search(question) and _PRELIMINARY_PHASE.search(question)
                and _DEFINITIVE_PHASE.search(question)):
            return ContractIntent(route='TR')
        if _AFTER_PRELIMINARY.search(question):
            return ContractIntent(route='R')
        route = focus_receipt(question, 'TR') if initial and final else 'T' if initial else 'R'
        return ContractIntent(route=route)
    if item is not None and _ACCEPTANCE.search(question) and _CRITERION.search(question):
        return ContractIntent(route='IA')
    return None


def gps_question_focus(question):
    """Keep the question text while dropping introductory and incidental duration context."""
    sentences = re.split(r'(?<=[?!.])\s+', question.strip())
    requests = [sentence for sentence in sentences if sentence.endswith('?') or _GPS_REQUEST_START.match(sentence)]
    request = ' '.join(requests) if requests else question
    request = _GPS_LEADING_CONTEXT.sub('', request, count=1)
    return ' '.join(_GPS_PERIOD_CONTEXT.sub(' ', request).split())


def explicit_document_scope_route(question):
    """Keep an explicit execution question out of the contract-term classifier."""
    question = gps_question_focus(question)
    location = _GPS_LOCATION.search(question)
    period = _GPS_PERIOD.search(question) or (location and _GPS_COMBINED_PERIOD.search(question))
    route = ('L' if location else '') + ('D' if period else '')
    return ContractIntent(route=route) if route else None


def explicit_clause_or_scope_guard(question):
    question = gps_question_focus(question)
    scope = explicit_document_scope_route(question)
    if scope and scope.route == 'LD' and not _TERM.search(question):
        return scope
    if _EXPLICIT_PAYMENT_WINDOW.search(question) and not requests_commercial_value(question):
        intent = explicit_contract_route(question)
        if intent and intent.route == 'P':
            return intent
    return None


def explicit_gps_contract_route(question, *, item=None):
    """Answer explicit questions about the location and execution period of the selected ET."""
    question = gps_question_focus(question)
    intent = explicit_contract_route(question, item=item)
    if intent is not None:
        return intent
    if _GPS_PROCEDURE_REQUEST.search(question):
        return ContractIntent(review='uncertain_question')
    if _ITEM_MEASUREMENT.search(question):
        if _SECOND_QUESTION.search(question):
            return ContractIntent(review='ambiguous_question_scope')
        return ContractIntent(route='IM')
    if (_QUANTITY_FOCUS.search(question) and (item is not None or _PLANNED_QUANTITY.search(question))
            and not requests_commercial_value(question)):
        if _SECOND_QUESTION.search(question):
            return ContractIntent(review='ambiguous_question_scope')
        return ContractIntent(route='IQ')
    if item is not None and (_ACCEPTANCE.search(question) or _PLANNED_QUANTITY.search(question)):
        return None
    return explicit_document_scope_route(question)


def requested_et_scope_with_term(question):
    """Identify an explicit request for both execution facts and contractual term."""
    focused = gps_question_focus(question)
    if not _ASK_TERM.search(focused) or _topics(focused) != ['V']:
        return None
    if (_INITIAL.search(focused) or _FINAL.search(focused) or requests_item_quantities(focused)
            or requests_item_measurement(focused) or requested_quantity_sources(focused)):
        return None
    scope = explicit_document_scope_route(focused)
    return scope.route if scope else None

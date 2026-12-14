"""Extract narrowly supported contract clauses with exact source provenance."""
import re

from .grounded_reply import render_reply
from .public_procurement import SourceEvidence


CLAUSE_FIELDS = {
    'P': 'payment', 'V': 'term', 'G': 'warranty',
    'R': 'final_receipt', 'T': 'provisional_receipt',
}
CLAUSE_ROUTES = ('P', 'V', 'G', 'R', 'T', 'TR', '')
CLAUSE_MIN_CONFIDENCE = 0.66

_NUMBERED = re.compile(r'^[ \t]*(?:\d+\.[ \t]+)?(?P<ref>\d+(?:\.\d+)+)\.[ \t]*(?P<first>.+)$')
_DURATION = r'(?:\d+(?:\s*\([^)]{1,60}\))?|um|dois|três|cinco|dez|quinze|vinte|trinta)'
_EXPLICIT_TIME = _DURATION + r'\s+(?:dias|meses|anos)'
_MATCHES = {
    'payment': re.compile(r'^O pagamento será efetuado (?:no prazo (?:máximo )?de |mensalmente em )'
                          r'(?:até )?' + _EXPLICIT_TIME + r'\b.*(?:liquidação da despesa|recebimento definitivo)', re.I),
    'term': re.compile(r'^O prazo de vigência (?:da contratação|do contrato) (?:é|será) de '
                       + _EXPLICIT_TIME + r'\b.*(?:contados?|a contar)\b', re.I),
    'warranty': re.compile(r'^(?:A licitante vencedora deverá prestar garantia pelo prazo|A garantia (?:do objeto|dos bens|dos produtos))'
                           r'.*(?:meses|anos).*', re.I),
    'final_receipt': re.compile(r'^(?:O recebimento definitivo (?:ocorrerá|será realizado)|'
                                r'Os (?:serviços|bens) serão recebidos definitivamente)\b', re.I),
    'provisional_receipt': re.compile(r'^Os (?:serviços|bens) serão recebidos provisoriamente\b', re.I),
}
_PARTICIPLE = r'(?:pag[oa]s?|liquidad[oa]s?|recebid[oa]s?|aceit[oa]s?|assinad[oa]s?|registrad[oa]s?|efetuad[oa]s?|medid[oa]s?)'
_EXECUTION_STATUS = re.compile(
    rf'\b(?:já\s+(?:(?:foi|foram)\s+{_PARTICIPLE}|fez\s+o\s+pagamento|'
    rf'(?:efetuou|efetuaram|pagou|pagaram|liquidou|liquidaram|assinou|assinaram|recebeu|receberam)|'
    rf'(?:aprovou|aprovaram|atestou|atestaram|validou|validaram)\s+(?:(?:o|a)\s+)?'
    rf'(?:recebimento|aceite|medição|ateste))|'
    rf'{_PARTICIPLE}\s+(?:ontem|hoje|na\s+semana\s+passada)|'
    rf'(?:quando|em\s+(?:que|qual)\s+data)\b.{{0,55}}\b(?:foi|foram)\s+{_PARTICIPLE})\b',
    re.I,
)
_ACTUAL_MEASUREMENT = re.compile(
    r'\b(?:já\s+(?:(?:foi|foram)\s+)?medid[oa]s?|já\s+med(?:iu|iram)|'
    r'(?:quando|quant[oa]s?|qual\s+(?:foi\s+)?(?:a\s+)?quantidade)\b[^?;]{0,100}\b'
    r'(?:med(?:iu|iram)|(?:foi|foram|ficou|ficaram)\s+medid[oa]s?)|'
    r'qual\s+foi\s+(?:a\s+)?quantidade\s+medida|'
    r'(?:houve|já\s+teve)\s+(?:(?:alguma|a|uma)\s+)?medição)\b', re.I,
)
_ACTUAL_QUANTITY = re.compile(
    r'\b(?:quant[oa]s?|qual\s+(?:(?:é|foi)\s+)?(?:a\s+)?quantidade)\b[^?;]{0,100}\b'
    r'(?:(?:já\s+)?(?:foi|foram)\s+(?:entregues?|executad[oa]s?|realizad[oa]s?|concluíd[oa]s?)'
    r'|já\s+(?:entreg(?:ou|aram)|execut(?:ou|aram)|realiz(?:ou|aram)|fez|fizeram|acontece(?:u|ram))'
    r'|(?:efetivamente|de\s+fato)\s+(?:entregues?|executad[oa]s?|realizad[oa]s?)'
    r'|faltam?\s+(?:ser\s+)?(?:entregar|executar|realizar|entregues?|executad[oa]s?))\b', re.I,
)
_INFORMAL_EXECUTION = re.compile(
    r'\b(?:deu|deram)\s+(?:a\s+)?baixa\b|'
    r'\b(?:deu|deram)\s+(?:o\s+)?aceite\b|'
    r'\bitem\s+[\d.]+\s+(?:já\s+)?passou\s+na\s+vistoria\b|'
    r'\b(?:pagamento|valor|depósito|repasse)(?:\s+total)?'
    r'(?:\s+d[ao]\s+(?:medição|fatura|nota)(?:\s+do\s+item\s+[\d.]+)?)?\s+(?:já\s+)?caiu\b|'
    r'\bjá\s+(?:consta|aparece)\s+(?:o\s+)?(?:pagamento|aceite|depósito)\b|'
    r'\b(?:nota|fatura)\s+(?:já\s+)?foi\s+quitada\b|'
    r'\bitem\s+[\d.]+\s+(?:já\s+)?foi\s+(?:aprovado\s+pela\s+fiscalização|executado|concluído|entregue)\b|'
    r'\b(?:recibo|comprovante)\s+já\s+saiu\b|'
    r'\bquant[oa]s?\b[^?;,]{0,65}\bpassaram\s+na\s+medição\b', re.I,
)
_ACTUAL_SERVICE = re.compile(
    r'\b(?:serviços?|itens?|item|atividades?|entregas?)'
    r'(?:\s+(?:[0-9]+(?:\.[0-9]+)*|d[eo]\s+item\s+[0-9]+(?:\.[0-9]+)*))?'
    r'\s+(?:já\s+)?(?:(?:foi|foram)\s+(?:executad[oa]s?|entregues?|concluíd[oa]s?|realizad[oa]s?|feit[oa]s?)'
    r'|terminou|terminaram|ficou\s+pront[oa]|ficaram\s+pront[oa]s)\b|'
    r'\b(?:fez|fizeram|terminou|terminaram|concluiu|concluíram|executou|executaram)\s+(?:o|a|os|as)\s+'
    r'(?:serviços?|itens?|item|atividades?|entregas?)\b', re.I,
)
_ACTUAL_MILESTONE = re.compile(
    r'\b(?:entrega|serviço|item|atividade)(?:\s+(?:do\s+item\s+)?\d+(?:\.\d+)*)?\s+'
    r'(?:já\s+)?(?:foi\s+(?:recebid[oa]|atendid[oa])|acabou)\b|'
    r'\b(?:manutenção|execução|separação)(?:\s+(?:do|das|dos)\s+[\w.]+(?:\s+[\d.]+)?)?'
    r',?\s+já\s+(?:acabou|ocorreu|aconteceu)\b|'
    r'\b(?:termin(?:ou|aram)|conclu(?:iu|íram))\s+(?:a|as|o|os)\s+'
    r'(?:coletas?|conferências?|manutenç(?:ão|ões)|inspeç(?:ão|ões))\b|'
    r'\b(?:assinou|assinaram)\s+(?:o\s+)?(?:aceite|ateste|termo de recebimento)\b|'
    r'\bcheg(?:ou|aram)\s+a\s+ser\s+(?:entregues?|executad[oa]s?|recebid[oa]s?)\b', re.I,
)
_QUESTION_CONTEXT = ('se ', 'caso ', 'quando ', 'sabendo que ', 'considerando que ', 'dado que ',
                     'depois que ', 'após ', 'embora ', 'ainda que ', 'antes que ')
_BEFORE_FINAL = re.compile(r'\bantes\s+d[oa]\s+(?:(?:recebimento|aceite|ateste|etapa)\s+)?definitiv[oa]\b', re.I)
_AFTER_INITIAL = re.compile(r'\b(?:após|depois\s+d[oa])\s+(?:(?:o|a)\s+)?'
                            r'(?:(?:recebimento|aceite|ateste|etapa)\s+)?(?:provisóri[oa]|inicial)\b', re.I)
_INITIAL = re.compile(r'\b(?:(?:recebimento|aceite|ateste|etapa)\s+(?:inicial|provisóri[oa])|'
                      r'primeir[oa]\s+(?:conferência|recebimento|aceite|ateste))\b', re.I)
_FINAL = re.compile(r'\b(?:(?:recebimento|aceite|ateste|etapa)\s+(?:final|definitiv[oa])|'
                    r'(?:fecha|encerra|formaliza)\s+(?:o\s+)?(?:aceite|recebimento)\s+final)\b', re.I)
_COMPARE_RECEIPTS = re.compile(r'\b(?:compare|diferença|difere|diferem|ambas|os\s+dois|as\s+duas)\b', re.I)
_PAYMENT_TIMING = re.compile(
    r'\b(?:quanto\s+tempo|quantos\s+dias|prazo)\b[^?]{0,75}'
    r'\b(?:para\s+(?:pagar|quitar|a\s+quitação)|d[eo]\s+pagamento|até\s+(?:pagar|quitar|a\s+quitação))\b'
    r'[^?]{0,60}\b(?:após|depois\s+d[oa]|a\s+partir\s+d[oa])\b', re.I,
)
_REPLY_TOPICS = {
    'P': re.compile(r'\b(?:pagamento|pagar|quitação)\b', re.I),
    'V': re.compile(r'\b(?:vigência|vigente|validade|duração)\b', re.I),
    'G': re.compile(r'\b(?:garantia|cobertura)\b', re.I),
    'T': re.compile(r'\b(?:provisóri[oa]|provisoriamente|inicial|preliminar)\b', re.I),
    'R': re.compile(r'\b(?:definitiv[oa]|definitivamente|final)\b', re.I),
}
_REPLY_LABELS = {'P': 'Prazo de pagamento', 'V': 'Vigência da contratação', 'G': 'Garantia prevista',
                 'T': 'Recebimento provisório', 'R': 'Recebimento definitivo'}


def asks_execution_status(question):
    """A contractual condition and the actual execution event require different records."""
    text = question.strip()
    questions = [part for part in re.split(r'(?<=[?!.])\s+', text) if part.endswith('?')]
    patterns = (_EXECUTION_STATUS, _ACTUAL_MEASUREMENT, _ACTUAL_QUANTITY, _INFORMAL_EXECUTION,
                _ACTUAL_SERVICE, _ACTUAL_MILESTONE)
    for part in questions or [text]:
        if part.casefold().startswith(_QUESTION_CONTEXT) and ',' in part:
            part = part.split(',', 1)[1]
        if any(pattern.search(part) for pattern in patterns):
            return True
    return False


def focus_receipt(question, route):
    """Constrain a receipt route when the other stage is an explicit time reference."""
    if route not in ('T', 'R', 'TR') or _COMPARE_RECEIPTS.search(question):
        return route
    if _INITIAL.search(question) and _BEFORE_FINAL.search(question):
        return 'T'
    if _FINAL.search(question) and _AFTER_INITIAL.search(question):
        return 'R'
    return route


def focus_clause(question, route):
    if route in ('T', 'R', 'TR') and _PAYMENT_TIMING.search(question):
        return 'P'
    return focus_receipt(question, route)


def numbered_clauses(text):
    for page_no, page in enumerate(text.split('\f'), 1):
        lines = page.splitlines()
        for pos, line in enumerate(lines):
            match = _NUMBERED.fullmatch(line)
            if not match:
                continue
            clause = [match['first']]
            for continuation in lines[pos + 1:]:
                if not continuation.strip() or _NUMBERED.fullmatch(continuation):
                    break
                clause.append(continuation)
            yield page_no, match['ref'], '\n'.join(clause)


def extract_clause_fields(sources):
    """Accept a field only when all matching clauses give the same explicit text."""
    spans = (SourceEvidence(quote, quote, url, ref, page)
             for text, url in sources for page, ref, quote in numbered_clauses(text))
    return clause_fields(spans)


def clause_fields(spans):
    """Resolve explicit clauses while keeping the provenance supplied by the reader."""
    candidates = {field: {} for field in CLAUSE_FIELDS.values()}
    for span in spans:
        normalized = ' '.join(span.text.split())
        if not normalized.endswith(('.', ':', ';')) or len(normalized) > 850:
            continue
        for field, pattern in _MATCHES.items():
            if pattern.search(normalized):
                body = normalized.rstrip('.:;')
                evidence = SourceEvidence(body, span.quote, span.source, span.ref, span.page)
                candidates[field].setdefault(body, evidence)
    return {field: next(iter(values.values())) for field, values in candidates.items() if len(values) == 1}

def render_clause_reply(raw, values):
    """A full clause goes after a colon, preserving its sentence structure."""
    raw = re.sub(r'\bSobre a pagamento\b', 'Sobre o pagamento', raw)
    for key in values:
        lead = re.search(rf'(?P<lead>[^.!?\n]+):\s*\[{key}\]', raw)
        if lead is None or not _REPLY_TOPICS[key].search(lead['lead']):
            return None
    return render_reply(raw, values)


def verified_clause_excerpt(values):
    """Present the verified passages when the generated lead is unsuitable."""
    excerpts = []
    for key, value in values.items():
        ending = '' if value.endswith(('.', '!', '?')) else '.'
        excerpts.append(f'{_REPLY_LABELS[key]}: {value}{ending}')
    return ' '.join(excerpts)

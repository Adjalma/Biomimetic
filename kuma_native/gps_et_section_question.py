"""Quote the relevant evidence sections of a selected, approved ET."""

from dataclasses import asdict
import re
import unicodedata

from .contract_conversation import asks_execution_status, review_response
from .contract_evaluation import inspect_answer
from .contract_intent import gps_question_focus
from .gps_contract import gps_evidence_lines, gps_sections, measurement_value_pending
from .public_procurement import SourceEvidence


_SECTION_REFERENCE = re.compile(
    r'\b(?:documentos? de referência|procedimento de referência|norma de referência|'
    r'revisão d[aoe] (?:procedimento|norma|documento)|seção 3\b(?!\.\d))\b', re.I,
)
_SECTION_SUBCONTRACTING = re.compile(r'\b(?:subcontrat\w+|seção 10\b(?!\.\d))\b', re.I)
_DOCUMENT = re.compile(r'\b(?:et|especificação técnica)\b', re.I)
_PARTY = {'12': re.compile(r'\b(?:contratada|prestadora|fornecedora)\b', re.I),
          '13': re.compile(r'\b(?:contratante|tomadora|Petrobras)\b', re.I)}
_PARTY_DUTY = re.compile(r'\b(?:obrigaç(?:ão|ões)|responsabilidades?|fica[m]? a cargo|'
                         r'cabe(?:m)? (?:ao?s?|às?)|ficam? obrigad[oa]s?|'
                         r'(?:deve[m]?|precisa[m]?|tem de)\s+(?:entregar|fornecer|disponibilizar|'
                         r'permitir|garantir|proteger|devolver|liberar|registrar|zelar))\b', re.I)
_PARTY_PERFORMED = re.compile(r'\b(?:já|quando)\b[^?!.]{0,45}\b(?:entregou|forneceu|disponibilizou|'
                              r'liberou|devolveu|registrou|cumpriu)\b', re.I)
_IMPUGNATION_POLICY = re.compile(
    r'\b(?:como|onde|em (?:qual|que) (?:local|canal|sistema))\b[^?!.]{0,64}\b'
    r'(?:protocol\w+|apresent\w+|registr\w+|envi\w+|encaminh\w+|formaliz\w+)\b[^?!.]{0,72}\b'
    r'(?:impugnaç(?:ão|ões)|contestaç(?:ão|ões)|recurso(?:s)? administrativo(?:s)?)\b', re.I,
)
_REFERENCE_CODE = re.compile(r'(?<![\w-])[a-z]{2,12}(?:\s*[-–]\s*|\s+)\d{1,10}(?![\w-])', re.I | re.ASCII)
_REVISION_WORD = re.compile(r'\brevis(?:ão|ões)\b', re.I)
_REVISION_VALUE = re.compile(r'\brevisão\s+(?!a (?:confirmar|definir|informar|preencher)\b)'
                             r'(?P<value>\d{1,6}[a-z]?|[a-z](?!\w))\b', re.I)
_EXTERNAL_VERSION = re.compile(r'\b(?:fora da ET|(?:mais recente|vigente|atual) no (?:catálogo|site)|'
                               r'publicad[ao] pelo órgão)\b', re.I)
_TERM_QUESTION = re.compile(
    r'\b(?:qual (?:é )?o significado d[eo]|o que significa|como a (?:ET|especificação técnica) define)\s+'
    r'(?P<term>[^?!.]+?)(?:\s+na\s+seç[aã]o\s+4(?:\.\d+)*)?[?!.]?\s*$', re.I,
)
_TERM_SOURCE = re.compile(r'\s+(?:na|nesta|nessa|segundo a|conforme a)\s+(?:ET|especificação técnica)\s*$', re.I)
_DEFINITION = re.compile(r'(?P<term>[\w][\w /()-]{0,90}?)\s*(?:\s+é\s+|\s+significa\s+|\s*:\s*)(?P<meaning>\S.*)', re.I)
_EXPLICIT_SECTION = re.compile(r'\bseç[aã]o\s+(1[0-3]|[1-9])(?:\.(\d+(?:\.\d+)*))?(?!\w|\.\d)', re.I)
_SECTION_SELECTION = re.compile(r'^\s*(?:na\s+|a\s+)?(?:seç[aã]o\s+)?(1[0-3]|[1-9])((?:\.\d+)*)\s*[.!?]?\s*$', re.I)
_SECTION_TOPICS = {
    '1': r'justificativa|por que o serviço foi solicitado|necessidade justifica a demanda|motivo da contratação|'
         r'problema levou à abertura da demanda',
    '2': r'objeto\b|incluíd[oa]s? no escopo|o que a (?:ET|especificação técnica) manda contratar',
    '4': r'definições|termos (?:a ET define|são definidos)|como a (?:ET|especificação técnica) define',
    '6': r'atividades (?:estão )?previstas|lista de atividades|tarefas fazem parte da execução',
    '7': r'requisitos técnicos|exigências técnicas|padrão técnico de entrega',
    '8': r'composição da equipe|(?:funções|profissionais)\b[^?]{0,32}\bna equipe|(?:precisa|deve) compor a equipe',
    '12': r'obrigações da contratada|contratada deve entregar|responsabilidades cabem à contratada|'
          r'entrega fica a cargo da contratada',
    '13': r'obrigações da Petrobras|cabe[m]? à Petrobras|Petrobras deve disponibilizar',
}
_TOPICS = {number: re.compile(rf'\b(?:{pattern})\b', re.I) for number, pattern in _SECTION_TOPICS.items()}
_TOPICS.update({'3': _SECTION_REFERENCE, '10': _SECTION_SUBCONTRACTING})
_GENERAL_HOW = re.compile(r'^\s*(?:como (?:pedir|solicitar|cadastrar|protocolar|obter)|onde (?:protocolar|solicitar|registrar)|'
                          r'quem (?:deve |pode )?(?:autorizar|aprovar))\b', re.I)
_ACTUAL = re.compile(r'\b(?:já (?:foi|foram|autorizou|aprovou|validou|revisou|houve)|na prática|'
                     r'quem (?:assinou|deferiu|autorizou|aprovou)|'
                     r'(?:assinou|deferiu|autorizou|aprovou) (?:hoje|ontem)|registro de autorização)\b', re.I)
_EXTERNAL = re.compile(r'\b(?:órgão emissor|lei vigente|norma (?:atualizada|mais recente)|'
                       r'vigente no (?:catálogo|site))\b', re.I)
_SECOND_REQUEST = re.compile(r'\?\s*\w|\b(?:e|também)\s+(?:qual|quais|quando|onde|quanto|como|quem|o que)\b', re.I)
_OTHER_FOCUS = re.compile(r'^\s*(?:(?:qual|quais|informe|mostre)\b[^?]{0,38}\b(?:local de execução|'
                          r'prazo de execução|evidência de aceite|quantidade do item)|onde (?:será|vamos)|'
                          r'quanto tempo (?:há|temos))\b', re.I)
_LABELS = {'1': 'Introdução', '2': 'Objeto', '3': 'Documentos de referência', '4': 'Definições',
           '5': 'Local de execução', '6': 'Atividades', '7': 'Requisitos técnicos', '8': 'Equipe',
           '9': 'Prazo de execução', '10': 'Subcontratação', '11': 'Medição',
           '12': 'Obrigações da contratada', '13': 'Obrigações da Petrobras'}


def _term_key(text):
    normalized = unicodedata.normalize('NFD', text.casefold().strip(' \t"“”‘’\''))
    normalized = ''.join(char for char in normalized if not unicodedata.combining(char))
    return ' '.join(normalized.split())


def _reference_code(raw):
    return re.sub(r'[\s–-]+', '', raw).casefold()


def _section_evidence_lines(content):
    """Keep line positions while excluding Markdown block quotes and fenced examples."""
    for line in gps_evidence_lines(content):
        yield '' if line.lstrip().startswith('>') else line


def _disputed_topic(reason, matches):
    result = review_response(reason, route='ET-section')
    references = tuple(dict.fromkeys(span.ref for span in matches.values()))
    if len(references) > 1:
        sections = ', '.join(references[:-1]) + ' e ' + references[-1]
        result['answer'] = f'Há registros diferentes nas seções {sections} da ET. Qual delas devo consultar?'
    else:
        result['answer'] = (f'Há registros diferentes na seção {references[0]} da ET. '
                            'Confirme qual registro vale na revisão aprovada.')
    result['conflicting_references'] = [asdict(span) for span in matches.values()]
    return result


def _reference_revision(document, source, section, target, *, exact_section=False):
    matches = {}
    for ref, row in gps_sections(document['content']):
        if ((ref != section and (exact_section or not ref.startswith(section + '.')))
                or row.get('status') not in (None, 'complete', 'approved', 'published')):
            continue
        content = row.get('content')
        if not isinstance(content, str):
            continue
        for line in _section_evidence_lines(content):
            if not line.strip():
                continue
            for statement in re.split(r'(?<=[.!?])\s+|;\s+', line.strip()):
                codes = {_reference_code(match[0]) for match in _REFERENCE_CODE.finditer(statement)}
                revision = list(_REVISION_VALUE.finditer(statement))
                if codes != {target} or len(revision) != 1 or len(statement.encode()) > 1000:
                    continue
                inspection = inspect_answer('', statement, '')
                if not inspection['monetary_amount_detected'] and not inspection['price_column_detected']:
                    matches.setdefault(revision[0]['value'].casefold(), SourceEvidence(statement, statement, source, ref))
    if not matches:
        return review_response('evidence_missing', route='ET-section')
    if len(matches) > 1:
        return _disputed_topic('gps_et_reference_revision_ambiguous', matches)
    span, = matches.values()
    return {'status': 'answered', 'route': 'ET-section', 'mode': 'verified_excerpt',
            'answer': f'Documentos de referência, seção {span.ref} da ET. “{span.quote}”',
            'evidence': {span.ref: asdict(span)}}


def _term_definition(document, source, key, section, *, exact_section=False):
    matches = {}
    for ref, row in gps_sections(document['content']):
        if ((ref != section and (exact_section or not ref.startswith(section + '.')))
                or row.get('status') not in (None, 'complete', 'approved', 'published')):
            continue
        content = row.get('content')
        if not isinstance(content, str):
            continue
        for line in _section_evidence_lines(content):
            for passage in re.split(r'(?<=[.!?])\s+', line.strip()):
                quote = passage.removeprefix('- ').strip()
                definition = _DEFINITION.fullmatch(quote)
                if (definition and _term_key(definition['term']) == key and len(quote.encode()) <= 1000
                        and not measurement_value_pending(definition['meaning'])):
                    inspection = inspect_answer('', quote, '')
                    if not inspection['monetary_amount_detected'] and not inspection['price_column_detected']:
                        matches.setdefault(_term_key(definition['meaning']), SourceEvidence(quote, quote, source, ref))
    if not matches:
        return review_response('evidence_missing', route='ET-section')
    if len(matches) > 1:
        return _disputed_topic('gps_et_definition_ambiguous', matches)
    span, = matches.values()
    return {'status': 'answered', 'route': 'ET-section', 'mode': 'verified_excerpt',
            'answer': f'Definições, seção {span.ref} da ET. “{span.quote}”', 'evidence': {span.ref: asdict(span)}}


def answer_et_section(document, source, question, *, selected_subsection=None):
    """Quote only completed sections of an already validated ET revision."""
    question = gps_question_focus(question)
    explicit = set(match[1] + (f'.{match[2]}' if match[2] else '') for match in _EXPLICIT_SECTION.finditer(question))
    if selected_subsection is not None:
        explicit = {selected_subsection}
    term = _TERM_QUESTION.search(question)
    codes = {_reference_code(match[0]) for match in _REFERENCE_CODE.finditer(question)} if _REVISION_WORD.search(question) else set()
    is_et = document['document_type'] in ('ET', 'especificacao_tecnica')
    if is_et and _IMPUGNATION_POLICY.search(question):
        return {**review_response('uncertain_question'),
                'answer': 'Para indicar o canal de protocolo, preciso do edital ou do procedimento aplicável à impugnação ou ao recurso.'}
    named_parties = {number for number, pattern in _PARTY.items() if is_et and pattern.search(question)}
    if named_parties and _PARTY_PERFORMED.search(question):
        return review_response('execution_evidence_required')
    parties = named_parties if _PARTY_DUTY.search(question) else set()
    subjects = explicit or ({'4'} if term else {number for number, pattern in _TOPICS.items() if pattern.search(question)})
    if not explicit and not term:
        subjects |= parties
    if codes and not explicit and not term:
        subjects.add('3')
    if not subjects:
        return None
    if _ACTUAL.search(question) or asks_execution_status(question):
        return review_response('execution_evidence_required')
    scoped = explicit or parties or _DOCUMENT.search(question)
    if _GENERAL_HOW.match(question) or _EXTERNAL.search(question) or _EXTERNAL_VERSION.search(question):
        return review_response('uncertain_question') if scoped else None
    if not scoped:
        return None
    if len(subjects) != 1 or _SECOND_REQUEST.search(question) or len(codes) > 1:
        return review_response('ambiguous_question_scope')
    if not explicit and _OTHER_FOCUS.search(question):
        return None
    if not is_et:
        return review_response('evidence_missing', route='ET-section')
    number, = subjects
    exact_section = selected_subsection is not None or bool(explicit and '.' in number)
    if codes and number.split('.')[0] == '3':
        code, = codes
        return _reference_revision(document, source, number, code, exact_section=exact_section)
    if term and number.split('.')[0] == '4':
        term_text = _TERM_SOURCE.sub('', term['term'])
        return _term_definition(document, source, _term_key(term_text), number, exact_section=exact_section)
    heading = _LABELS[number.split('.')[0]]
    evidence = {}
    for ref, row in gps_sections(document['content']):
        if ((ref != number and (exact_section or not ref.startswith(number + '.')))
                or row.get('status') not in (None, 'complete', 'approved', 'published')):
            continue
        content = row.get('content')
        if not isinstance(content, str):
            continue
        lines = list(_section_evidence_lines(content))
        active_lines = [index for index, line in enumerate(lines) if line.strip()]
        if not active_lines:
            continue
        selected = slice(active_lines[0], active_lines[-1] + 1)
        original = content.replace('\r\n', '\n').split('\n')
        if original[selected] != lines[selected]:
            return review_response('evidence_missing', route='ET-section')
        quote = '\n'.join(lines[selected]).strip()
        if len(quote.encode()) > 1000:
            return review_response('evidence_missing', route='ET-section')
        inspection = inspect_answer('', quote, '')
        if inspection['monetary_amount_detected'] or inspection['price_column_detected']:
            return review_response('evidence_missing', route='ET-section')
        if measurement_value_pending(quote):
            continue
        span = SourceEvidence(quote, quote, source, ref)
        if ref in evidence and evidence[ref] != span:
            return review_response('gps_conflicting_section', route='ET-section')
        evidence.setdefault(ref, span)
    if not evidence or sum(len(span.quote.encode()) for span in evidence.values()) > 1800:
        return review_response('evidence_missing', route='ET-section')
    answer = ' '.join(f'{heading}, seção {ref} da ET. “{span.quote}”' for ref, span in evidence.items())
    return {'status': 'answered', 'route': 'ET-section', 'mode': 'verified_excerpt', 'answer': answer,
            'evidence': {ref: asdict(span) for ref, span in evidence.items()}}


def answer_et_section_followup(document, source, question, snapshot, followup):
    """Resolve a pending clause selection only in its original ET revision."""
    if not isinstance(followup, dict) or 'section_question' not in followup:
        return None
    choice = _SECTION_SELECTION.fullmatch(question)
    if choice is None:
        return None
    if any(followup.get(key) != snapshot[key] for key in ('id', 'updated_at', 'document_sha256')):
        return review_response('gps_snapshot_mismatch')
    original = followup['section_question']
    if not isinstance(original, str) or not original.strip() or len(original.encode()) > 512:
        return review_response('gps_invalid_request')
    pending = answer_et_section(document, source, original)
    if not pending or not pending.get('conflicting_references'):
        return review_response('gps_invalid_request')
    selected = ''.join(choice.groups())
    if selected not in {span['ref'] for span in pending['conflicting_references']}:
        return {**pending, 'followup': followup}
    return answer_et_section(document, source, original, selected_subsection=selected)

"""Conservative GPS review criteria. Only structured checks and explicit clauses settle a criterion."""
from collections import defaultdict
import re
import unicodedata

from .gps_contract import ET_SECTION_CODES, gps_evidence_lines, gps_ppu_rows, gps_sections


CHECKLIST = (
    ('a', 'Escopo delimitado', ('2', '6'), r'fora do escopo|exclus[ao]'),
    ('b', 'Entregáveis definidos', ('6', '11'), None),
    ('c', 'Indicadores de qualidade e SLA', ('7', '11'), r'indicador|\bsla\b|\bkpi\b'),
    ('d', 'Requisitos SMS/HSE', ('6', '7', '12'), r'\bsms\b|\bhse\b|seguranca do trabalho|\bepi\b'),
    ('e', 'Qualificação da mão de obra', ('8',), r'experiencia|qualificacao|habilitacao|certificacao'),
    ('f', 'Documentos aplicáveis', ('3',), None),
    ('g', 'Critérios de aceitação', ('11',), None),
    ('h', 'Critérios de medição', ('11',), None),
    ('i', 'Garantias', ('7', '12'), r'garantia'),
    ('j', 'Interfaces com outras disciplinas', ('2', '5', '6', '13'), r'interfac|acessos|cadastro'),
)

LABOR = (
    ('1', 'Pessoalidade', r'pessoalidade|substituicao de (?:empregado|profissional)'),
    ('2', 'Subordinação', r'subordinacao|ordens diretas|dirigira diretamente'),
    ('3', 'Habitualidade', r'habitualidade|dedicacao exclusiva'),
    ('4', 'Onerosidade direta', r'pagara diretamente|pagamento direto|salario'),
    ('5', 'Fornecimento de EPI ou uniforme', r'\bepi\b|uniforme'),
    ('6', 'Controle de jornada', r'jornada|ponto individual|horario individual'),
    ('7', 'Treinamentos exclusivos', r'treinamento exclusivo'),
    ('8', 'Exigência de nomes', r'nomes especificos|identificacao nominal'),
    ('9', 'Integração hierárquica', r'hierarquia|estrutura hierarquica'),
    ('10', 'Responsabilidade solidária', r'responsabilidade solidaria'),
    ('11', 'Atividade-fim e subcontratação', r'atividade.fim|subcontratacao'),
    ('12', 'Obrigações trabalhistas', r'obrigacoes trabalhistas|encargos trabalhistas'),
    ('qualificacao', 'Cargos, senioridade, salários, qualificação e preposto', r'cargo|senioridade|salario|qualificacao|preposto'),
    ('postos', 'Uso excepcional de postos ou humano-hora', r'posto de servico|humano.hora|homem.hora'),
)

DISCRETE_UNITS = frozenset({'un', 'unidade', 'unidades', 'km', 'm', 'm2', 'm²', 'm3', 'm³', 'turma', 'turmas',
                           'lote', 'lotes', 'relatorio', 'relatorios', 'ensaio', 'ensaios', 'peca', 'pecas'})
LABOR_MODEL = re.compile(r'\bposto[s]?\b|dedicacao exclusiva|humano.hora|homem.hora')
EXPLICIT_CONFLICTS = {
    '2': r'(?:a contratante|a petrobras) (?:dara|emitira) ordens diretas (?:aos|aos seus) empregados da contratada',
    '4': r'(?:a contratante|a petrobras) pagara diretamente (?:os salarios|a remuneracao) dos empregados da contratada',
    '6': r'(?:a contratante|a petrobras) controlara (?:diretamente )?(?:o ponto individual|a jornada individual) dos empregados da contratada',
}
EXPLICIT_SAFEGUARDS = {
    '2': r'a contratada (?:supervisionara|dirigira|gerenciara) (?:seu pessoal|sua equipe|seus empregados)',
    '6': r'(?:a contratante|a petrobras) nao controlara (?:o ponto individual|a jornada individual) dos empregados da contratada',
    '12': r'a contratada (?:respondera|e responsavel) (?:pelas|pelos) (?:obrigacoes|encargos) trabalhistas de seus empregados',
}
FINANCIAL_CODES = {'financial_text', 'financial_field'}
STRUCTURE_CODES = {'missing_et_section', 'conflicting_et_section'}


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))


def criterion(key, title, result, conclusion, evidence=()):
    return {'id': key, 'title': title, 'result': result, 'conclusion': conclusion, 'evidence': list(evidence)}


def et_span(ref, quote):
    return {'source': 'ET', 'ref': ref, 'quote': quote}


def candidate_evidence(index, refs, pattern=None):
    for ref in refs:
        for span, text in index[ref]:
            if pattern is None or re.search(pattern, text):
                return [span]
    return []


def review_criteria(et, ppu, audit, *, global_service=False):
    index = defaultdict(list)
    for ref, section in gps_sections(et['content']):
        if section.get('status') not in (None, 'complete', 'approved', 'published'):
            continue
        content = section.get('content')
        if not isinstance(content, str):
            continue
        for line in gps_evidence_lines(content):
            if line.strip():
                index[ref.split('.')[0]].append((et_span(ref, line), normalized(line)))

    findings = audit['findings']
    conflicts = {f['ref'].split('.')[0] for f in findings if f['code'] == 'conflicting_et_section'}
    structure = []
    for number, name in enumerate(ET_SECTION_CODES, 1):
        ref = str(number)
        found = candidate_evidence(index, (ref,))
        conflict = ref in conflicts
        outcome = 'finding' if conflict or not found else 'verified'
        conclusion = 'Redações concorrentes requerem confirmação.' if conflict else (
            'Conteúdo localizado na numeração da ET.' if found else 'Seção sem conteúdo verificável nesta revisão.')
        structure.append(criterion(ref, name, outcome, conclusion, found))
    structure.append(criterion('conteudo', 'Clareza e conteúdo mínimo aplicável', 'pending',
                               'Conferir o conteúdo de cada seção contra o procedimento aplicável.'))

    quantities = [f for f in findings if f['code'] not in STRUCTURE_CODES | FINANCIAL_CODES]
    ppu_rows = gps_ppu_rows(ppu['content'])
    units = [normalized(row['unit']).strip() for row in ppu_rows if isinstance(row.get('unit'), str)]
    whole_service = global_service and units == ['servico']
    continuous_or_unknown = not whole_service and any(unit not in DISCRETE_UNITS for unit in units)
    coverage_confirmed = (bool(ppu_rows) and not conflicts
                          and len(ppu_rows) == len(units) == audit['items'] == audit['matched_quantities'] == audit['measurement_links'])
    scope = candidate_evidence(index, ('6',))
    measurement = candidate_evidence(index, ('11',))
    quantity_details = [finding for finding in quantities if finding['calculation'] and finding['evidence']]
    evidence = scope + measurement
    quantitative_text = (f"{audit['matched_quantities']}/{audit['items']} quantidades coincidem. "
                         f"{audit['measurement_links']} vínculos de medição encontrados.")
    if quantity_details:
        first = quantity_details[0]
        values = first['calculation']
        quantitative_text += (f" Item {first['item']}: a ET prevê {values['et']} e a PPU registra {values['ppu']}. "
                              f"Diferença de {values['difference']}. {first['action']}")
        evidence = first['evidence']
    quantitative = [
        criterion('vinculos', 'Correspondência entre ET, PPU e medição', 'finding' if quantities else (
            'verified' if coverage_confirmed else 'pending'), quantitative_text, evidence),
        criterion('prazo', 'Plausibilidade de unidades contínuas', 'pending' if continuous_or_unknown or not coverage_confirmed else 'not_applicable',
                  'Confirmar o regime das unidades e a memória de cálculo aplicável.' if continuous_or_unknown else (
                      'A correspondência das unidades ainda precisa ser confirmada.' if not coverage_confirmed else
                      'O edital e o cronograma vinculam o serviço global às entregas do contrato.' if whole_service else
                      'A PPU examinada não contém horas, dias, meses ou postos.')),
    ]

    incomplete = any('measurement' in f['code'] for f in quantities)
    checklist = []
    for key, title, refs, pattern in CHECKLIST:
        candidates = candidate_evidence(index, refs, pattern)
        status = 'pending'
        conclusion = 'Trecho localizado. Aplicabilidade e suficiência aguardam revisão.' if candidates else (
            'A fonte disponível não sustenta uma decisão sobre este critério.')
        if key == 'b' and scope and not any(f['code'] in ('unanchored_item', 'missing_ppu_item',
                'ppu_description_mismatch', 'incorporated_activity_separate_ppu') for f in quantities) and coverage_confirmed:
            status = 'verified'
            conclusion = f"A lista da seção 6 identifica os {audit['items']} serviços vinculados à PPU."
        if key == 'a' and candidates and scope and coverage_confirmed and not quantities:
            status = 'verified'
            conclusion = 'A ET identifica as parcelas mensuráveis e explicita um limite de escopo.'
            candidates = list({(span['ref'], span['quote']): span for span in scope + candidates}.values())
        if key in ('g', 'h') and audit['items']:
            if audit['measurement_links'] == audit['items'] and not incomplete and '11' not in conflicts:
                status = 'verified'
                conclusion = f"Cada um dos {audit['items']} itens tem critério de medição com campos de aceite."
            elif incomplete:
                status = 'finding'
                conclusion = 'Existem critérios ausentes, incompletos ou inconsistentes. Consulte os achados de medição.'
        checklist.append(criterion(key, title, status, conclusion, candidates))

    labor = []
    labor_refs = ('6', '7', '8', '9', '10', '12', '13')
    labor_lines = [entry for ref in labor_refs for entry in index[ref]]
    for key, title, pattern in LABOR:
        matched = [span for span, text in labor_lines
                   if key in EXPLICIT_CONFLICTS and re.fullmatch(EXPLICIT_CONFLICTS[key] + r'\.?', text.strip())]
        if matched:
            labor.append(criterion(key, title, 'finding', 'A cláusula atribui controle direto à contratante. Submeter à revisão e confirmar a redação com as partes.', matched))
        else:
            if (key == 'postos' and coverage_confirmed and not continuous_or_unknown
                    and not any(LABOR_MODEL.search(text) for _, text in labor_lines)):
                labor.append(criterion(key, title, 'not_applicable',
                                       'As parcelas desta PPU usam unidades de entrega ou dimensão, sem disponibilidade por posto.', scope))
                continue
            safeguards = [span for span, text in labor_lines if key in EXPLICIT_SAFEGUARDS
                          and re.fullmatch(EXPLICIT_SAFEGUARDS[key] + r'\.?', text.strip())]
            candidates = safeguards or candidate_evidence(index, labor_refs, pattern)
            conclusion = ('A ET registra uma salvaguarda expressa. A análise de aplicabilidade segue pendente.' if safeguards
                          else 'A aplicabilidade e as cláusulas precisam de conferência trabalhista.')
            labor.append(criterion(key, title, 'pending', conclusion, candidates))

    money = any(f['code'] in FINANCIAL_CODES for f in findings)
    expert = [
        criterion('coerencia', 'Coerência ET e PPU', quantitative[0]['result'], quantitative_text, evidence),
        criterion('precos', 'Documento técnico sem valores comerciais', 'finding' if money else 'verified',
                  'Há campo ou texto financeiro na revisão.' if money else 'A conferência local não encontrou campos preenchidos ou texto monetário.'),
        criterion('riscos', 'Riscos de execução e liberação', 'pending',
                  'Revisar a profundidade técnica, a base normativa e os riscos restantes antes de deliberar.'),
    ]
    return {'p1_estrutura': structure, 'p2_quantitativos': quantitative, 'p3_checklist': checklist,
            'p4_riscos_mo': labor, 'p5_especialista': expert}

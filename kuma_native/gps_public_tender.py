"""Read a public tender into an evidence-backed GPS technical draft."""
from dataclasses import asdict
from hashlib import sha256
import json
import re

from .document_evidence import DocumentReview
from .gps_audit_policy import AuditPolicy, apply_audit_policy
from .gps_contract import canonical_gps_unit
from .gps_long_demand import draft_long_demand
from .gps_demand_review import draft_review_packets
from .gps_evidence_prose import write_tender_prose
from .public_procurement import SourceEvidence, pncp_items


SUPPORTED_TENDERS = {'calibração': '80257355000108-1-000498/2026', 'drenagem': '46638714000120-1-000387/2026'}
_CAL_ROW = re.compile(r'^\s*(\d+)\s{2,}(.*?)\s{2,}(\d+)\s+(UN|Unidade)\s+R\$', re.I)
_CATALOG = re.compile(r'^\s*\d{3,4}-\d+/\d+\s*$')
_PRODUCT = re.compile(r'^\s*8\.[1-4]\.\d+\.\s+Produto\s+(\d+)\s+[-–]\s+(.+[^.])$', re.I)
_CLAUSE = re.compile(r'^\s*(\d+(?:\.\d+)+)\.?[ \t]+(\S.*)$')


def _clean(text):
    return ' '.join(text.split())


def _section_text(spans):
    return '\n'.join(dict.fromkeys(_clean(span.text).replace(';', ',') for span in spans))


def _rendered(span, text):
    return SourceEvidence(text, span.quote, span.source, span.ref, span.page)


def _document_clauses(pages):
    for number, page in enumerate(pages, 1):
        current = None
        for line in [*page.splitlines(), '']:
            match = _CLAUSE.fullmatch(line)
            if current and (match or not line.strip()):
                ref, lines = current
                yield number, ref, '\n'.join(lines)
                current = None
            if match:
                current = (match[1], [match[2]])
            elif current:
                current[1].append(line)


class TenderEvidence:
    def __init__(self, documents):
        self.documents = documents
        self.pages = {role: document['text'].split('\f') for role, document in documents.items()}
        self.clauses = {role: list(_document_clauses(pages)) for role, pages in self.pages.items()}

    def clause(self, role, ref, start, *, contains=''):
        hits = [SourceEvidence(_clean(quote), quote, self.documents[role]['source'], ref, page)
                for page, number, quote in self.clauses[role]
                if number == ref and _clean(quote).startswith(start) and contains in _clean(quote)]
        values = {span.text: span for span in hits}
        if len(values) != 1:
            raise DocumentReview(f'clause_missing_or_conflicting:{role}:{ref}')
        return next(iter(values.values()))

    def passage(self, role, start, end):
        hits = []
        for page, value in enumerate(self.pages[role], 1):
            for match in re.finditer(re.escape(start) + r'.{0,1600}?' + re.escape(end), value, re.S):
                quote = match[0]
                hits.append(SourceEvidence(_clean(quote), quote, self.documents[role]['source'], start, page))
        values = {span.text: span for span in hits}
        if len(values) != 1:
            raise DocumentReview(f'passage_missing_or_conflicting:{role}:{start}')
        return next(iter(values.values()))

    def signature(self, role, pattern):
        if not re.search(pattern, self.documents[role]['text'], re.I | re.M):
            raise DocumentReview(f'incompatible_attachment:{role}')

    def calibration_items(self):
        rows = {}
        started = False
        fragments = []
        item = None
        for page, content in enumerate(self.pages['edital'], 1):
            for line in content.splitlines():
                if 'GRUPO 1 - SERVIÇOS TÉCNICOS DE MANUTENÇÃO' in line:
                    started = True
                if not started:
                    continue
                stripped = line.strip()
                if 'VALOR TOTAL GRUPO 1' in stripped:
                    if item is not None:
                        if item[0] in rows:
                            raise DocumentReview('duplicate_group_item')
                        rows[item[0]] = (*item[1:], _clean(' '.join(fragments)))
                    return rows
                if _CATALOG.fullmatch(line):
                    if item is not None:
                        if item[0] in rows:
                            raise DocumentReview('duplicate_group_item')
                        rows[item[0]] = (*item[1:], _clean(' '.join(fragments)))
                    item, fragments = None, []
                    continue
                if match := _CAL_ROW.match(line):
                    if item is not None:
                        raise DocumentReview('ambiguous_group_item')
                    identifier, description, amount, unit = match.groups()
                    item = (int(identifier), amount, unit,
                            SourceEvidence(amount, line, self.documents['edital']['source'], f'Item {identifier}', page))
                    fragments.append(description)
                elif stripped and line.startswith('       ') and not re.search(
                    r'Qtde|CatMat|CatSer|Critério|PREÇOS|^R\$|^ADE DE|^ACEITABILID|^Máximo R\$|'
                    r'CONTINUAÇÃO|Página \d+ de \d+|Avenida General|E-mail:|^\*CG|^Preço Unitário|^Nº ', stripped, re.I
                ):
                    fragments.append(stripped)
        raise DocumentReview('group_table_missing')


def _rule(opinion, criterion, span, *, section=None, operation='existing_check'):
    rule = {'opinion': opinion, 'criterion': criterion, 'rule_quote': _clean(span.quote),
            'source': f'{span.source}' + (f'#page={span.page}' if span.page else ''),
            'operation': operation}
    if section:
        rule.update(operation='required_clause', sections=[section], clauses=[_section_text([span])])
    return rule


def _calibration(evidence, items):
    evidence.signature('edital', r'PREGÃO ELETRÔNICO N[.º°\s]*083/2026')
    evidence.signature('revisao', r'ERRATA N[º°]\s*01 AO EDITAL E AO TERMO DE REFERÊNCIA')
    evidence.signature('revisao', r'ressalvado o Item 23')
    obj = evidence.clause('edital', '1.1', 'O objeto da presente licitação é a contratação de serviços técnicos',
                          contains='conforme especificações da planilha abaixo')
    table = evidence.calibration_items()
    if not table or set(table) != set(range(1, max(table) + 1)):
        raise DocumentReview('group_table_incomplete')
    parcels, quantities = [], []
    for identifier, (quantity, unit, span, description) in sorted(table.items()):
        record = items.get(identifier)
        if (not record or quantity != record['quantity'].text or
                canonical_gps_unit(unit) != canonical_gps_unit(record['unit'].text) or not description):
            raise DocumentReview(f'item_pdf_pncp_conflict:{identifier}')
        parcels.append((description.replace(';', ','), quantity, unit))
        quantities.append(span)
    trace = evidence.passage('edital', 'Calibração RBC (Rede Brasileira de Calibração) Conjunto',
                             'acreditação da Cgcre/Inmetro.')
    place = evidence.passage('edital', 'Atendimento In Loco:', 'Recursos Hídricos (LABRH/UEPG).')
    context = evidence.passage('edital', '3.1 A solução proposta para a presente contratação',
                               'Trabalho e Plano de Aplicação dos recursos.')
    service_regime = evidence.passage('edital', 'Forma de Execução: Sob demanda', 'chamados técnicos do LABRH/UEPG.')
    remedies = evidence.clause('edital', '8.4', 'Os produtos ou serviços poderão ser rejeitados')
    deadline = evidence.clause('edital', '8.2.1', 'Os serviços de calibração')
    acceptance = evidence.clause('edital', '8.2.3', 'O recebimento definitivo dos serviços')
    acceptance = _rendered(acceptance, 'Laudos de manutenção e certificados de calibração com selo RBC/Cgcre, '
                                       'conforme o serviço, com ateste da fiscalização')
    qualification = evidence.clause('edital', '9.1.5', 'utilizar empregados habilitados')
    labor = evidence.clause('edital', '9.1.6', 'responsabilizar-se por todas as obrigações trabalhistas')
    schedule = evidence.clause('edital', '9.1.16', 'prestar o serviço no horário')
    controls = evidence.clause('edital', '8.10', 'A gestão e a fiscalização')
    payment = evidence.clause('edital', '9.2.6', 'efetuar o pagamento ao Contratado')
    workforce = evidence.clause('edital', '9.1.1', 'executar os serviços conforme especificações')
    subcontract = evidence.clause('edital', '13.1', 'É vedada')
    exec_guarantee = evidence.clause('edital', '15.1', 'Não haverá exigência')
    warranty = evidence.clause('edital', '9.3', 'Para a parcela de serviços')
    safety = evidence.passage('edital', 'inspeções funcionais, ajustes, limpezas técnicas, lubrificação, verificações de segurança',
                              'substituição preventiva de peças sujeitas a desgaste natural.')
    revision = evidence.passage('revisao', 'ressalvado o Item 23', 'Estudo Técnico Preliminar.')
    group = evidence.passage('edital', 'GRUPO 1 - SERVIÇOS TÉCNICOS DE MANUTENÇÃO', 'CORRETIVA E CALIBRAÇÃO')
    source_ref = _rendered(revision, 'Edital final, Anexo I e Errata 01. A retificação do item 23 pertence ao '
                                     'fornecimento de bens. Esta minuta cobre somente o Grupo 1.')
    answers = {'1': [context], '2': [group, _rendered(obj, 'O Grupo 1 cobre manutenção preventiva, corretiva e '
               'calibração metrológica dos instrumentos do LABRH. O ensaio de proficiência do item 13 '
               'e o fornecimento de bens ficam fora desta minuta.')], '3': [source_ref], '4': [trace], '5': [place],
               '7': [trace, deadline, remedies, exec_guarantee, warranty], '8': [qualification, trace],
               '9': [service_regime, deadline, schedule],
               '10': [subcontract], '11': [acceptance], '12': [labor, safety, workforce],
               '13': [controls, place, payment]}
    mappings = [('p1_estrutura','conteudo',trace,'7'), ('p3_checklist','a',group,'2'),
                ('p3_checklist','c',deadline,'7'),
                ('p3_checklist','e',qualification,'8'), ('p3_checklist','i',exec_guarantee,'7'),
                ('p3_checklist','j',place,'13'), ('p4_riscos_mo','1',workforce,'12'),
                ('p4_riscos_mo','4',payment,'13'), ('p4_riscos_mo','11',subcontract,'10'),
                ('p4_riscos_mo','10',labor,'12'), ('p4_riscos_mo','12',labor,'12'), ('p4_riscos_mo','qualificacao',trace,'8')]
    return parcels, quantities, answers, mappings, False


def _drainage(evidence, items):
    evidence.signature('edital', r'CONCORRÊNCIA ELETRÔNICA Nº 008/2026')
    evidence.signature('revisao', r'TERMO DE ESCLARECIMENTO Nº 01/2026')
    scope = evidence.passage('revisao', 'CONFIRMA-SE que o objeto da presente licitação é exclusivamente a prestação de serviços',
                             'execução de obras civis ou o fornecimento de materiais.')
    schedule = evidence.passage('revisao', 'Para a formulação das propostas financeiras, os únicos documentos',
                                'dos quais a licitante já dispõe.')
    geo = evidence.passage('tecnico', 'Para os levantamentos de dados e de campo deverá ser utilizada a referência geográfica',
                           'Brasileiro (SIRGAS 2000).')
    place = evidence.passage('tecnico', 'território da área urbana do município de', 'Tremembé.')
    acceptance = evidence.clause('edital', '3.10', 'Os serviços serão recebidos definitivamente')
    acceptance = _rendered(acceptance, 'Termo detalhado da fiscalização após conferir quantidade e qualidade dos '
                                       'produtos a partir dos relatórios e documentos apresentados')
    qualification = evidence.passage('revisao', 'Na Fase de Habilitação:', '7.24 do Edital.')
    names = evidence.passage('revisao', 'Na Fase de Emissão da Ordem de Serviço:', '(Anexo IV).')
    supervision = evidence.clause('edital', '8.5.1', 'Exercer o poder de mando')
    prohibition = evidence.clause('edital', '8.5', 'Não praticar atos de ingerência')
    safety = evidence.clause('edital', '7.6', 'Manter durante a prestação de serviços')
    labor = evidence.clause('edital', '7.4', 'Responsabilizar-se por todos os encargos sociais')
    consortium = evidence.clause('edital', '2.2.3.3', 'as empresas consorciadas serão responsáveis solidariamente')
    payment = evidence.clause('edital', '5.4', 'Os pagamentos deverão ocorrer através de crédito')
    staffing = evidence.clause('edital', '3.3.1', 'A comprovação de vínculo profissional')
    warranty = evidence.clause('edital', '11.1', 'A garantia das obrigações assumidas',
                               contains='da ordem de 5% (cinco por cento)')
    warranty = _rendered(warranty, 'A garantia de execução corresponde a 5% do valor do contrato.')
    subcontract = evidence.clause('edital', '12.1.2', 'A subcontratação depende de autorização prévia')
    interface = evidence.clause('edital', '8.6', 'Fornecer por escrito as informações necessárias')
    indicator = evidence.passage('tecnico', 'Mapear a infraestrutura', 'identificados')
    indicator = _rendered(indicator, 'Indicador de diagnóstico: quantidade de dispositivos de drenagem mapeados '
                                    'e pontos críticos identificados.')
    if set(items) != {1}:
        raise DocumentReview('global_service_item_ambiguous')
    record = items[1]
    global_contract = evidence.passage('edital', 'CRITÉRIO DE JULGAMENTO:', 'MENOR PREÇO GLOBAL.')
    if record['quantity'].text != '1' or canonical_gps_unit(record['unit'].text) != 'serviço':
        raise DocumentReview('global_service_quantity_unconfirmed')
    products = {}
    for page, text in enumerate(evidence.pages['tecnico'], 1):
        for line in text.splitlines():
            if (match := _PRODUCT.fullmatch(line)) and '....' not in line:
                number, label = match.groups()
                if number in products:
                    raise DocumentReview('duplicate_tender_milestone')
                products[number] = SourceEvidence(f'Produto {number} - {label.strip()}', line,
                                                   evidence.documents['tecnico']['source'], f'Produto {number}', page)
    if sorted(products) != [f'{n:02}' for n in range(1, 8)]:
        raise DocumentReview('tender_milestones_unconfirmed')
    source_ref = _rendered(schedule, 'Edital republicado, termo de referência e esclarecimento 01/2026.')
    milestones = _rendered(schedule, 'O cronograma físico-financeiro vincula a execução aos produtos previstos '
                                     'no termo de referência.')
    answers = {'1': [scope], '2': [scope], '3': [source_ref], '4': [geo], '5': [place],
               '7': [geo, indicator, warranty, *products.values()], '8': [qualification, names], '9': [milestones],
               '10': [subcontract], '11': [acceptance], '12': [labor, safety, staffing, consortium],
               '13': [prohibition, supervision, interface, payment]}
    mappings = [('p1_estrutura','conteudo',geo,'7'), ('p3_checklist','a',scope,'2'),
                ('p3_checklist','c',indicator,'7'), ('p3_checklist','d',safety,'12'),
                ('p3_checklist','e',qualification,'8'), ('p3_checklist','i',warranty,'7'),
                ('p3_checklist','j',interface,'13'), ('p4_riscos_mo','1',staffing,'12'),
                ('p4_riscos_mo','4',payment,'13'), ('p4_riscos_mo','5',safety,'12'),
                ('p4_riscos_mo','8',names,'8'), ('p4_riscos_mo','11',subcontract,'10'),
                ('p4_riscos_mo','12',labor,'12'), ('p4_riscos_mo','qualificacao',qualification,'8')]
    return [('Revisão do Plano Diretor de Macrodrenagem', '1', record['unit'].quote)], [global_contract], answers, mappings, True


def read_public_tender(*, family, contract, documents, records, items_source, context, count):
    if SUPPORTED_TENDERS.get(family) != contract:
        raise DocumentReview('unsupported_public_tender')
    roles = {'edital', 'revisao', 'tecnico'} if family == 'drenagem' else {'edital', 'revisao'}
    if set(documents) != roles:
        raise DocumentReview('tender_attachments_missing_or_ambiguous')
    evidence = TenderEvidence(documents)
    try:
        items = pncp_items(records, items_source)
    except (KeyError, TypeError, AttributeError) as error:
        raise DocumentReview('invalid_public_items') from error
    reader = {'calibração': _calibration, 'drenagem': _drainage}[family]
    parcels, quantities, spans, mappings, global_service = reader(evidence, items)
    answers = {number: _section_text(values) for number, values in spans.items()}
    request = 'Entregas mensuráveis:\n' + '\n'.join(' | '.join(row) for row in parcels)
    draft = draft_long_demand(request, contract=contract, context=context, count=count, confirmed_sections=answers)
    if draft['status'] != 'draft' or draft['unresolved']:
        raise DocumentReview(f'tender_draft_incomplete:{",".join(draft["pending"])}')
    for section, values in spans.items():
        draft['evidence'][section] = {'source': 'anexos publicados', 'passages': [asdict(span) for span in values]}
    draft['evidence']['6']['published_quantities'] = [asdict(span) for span in quantities]
    draft['evidence']['6']['official_items'] = {str(key): {field: asdict(span) for field, span in value.items()}
                                              for key, value in items.items() if key <= len(parcels)}

    rules = [_rule(op, key, span, section=section) for op, key, span, section in mappings]
    rules += [_rule('p1_estrutura', number, values[0]) for number, values in spans.items()]
    scope = spans['2'][0]
    acceptance = spans['11'][0]
    rules += [_rule('p1_estrutura', '6', quantities[0]), _rule('p3_checklist', 'b', quantities[0]),
              _rule('p3_checklist', 'f', spans['3'][0], section='3'), _rule('p3_checklist', 'g', acceptance),
              _rule('p3_checklist', 'h', acceptance),
              _rule('p2_quantitativos', 'vinculos', quantities[0]), _rule('p2_quantitativos', 'prazo', quantities[0]),
              _rule('p4_riscos_mo', 'postos', quantities[0]),
              _rule('p5_especialista', 'coerencia', quantities[0]),
              _rule('p5_especialista', 'precos', scope), _rule('p5_especialista', 'riscos', scope, operation='rollup')]
    if family == 'drenagem':
        rules += [_rule('p4_riscos_mo', key, spans['13'][0], section='13') for key in ('2', '9')]
        labor, _, _, consortium = spans['12']
        solidarity = _rule('p4_riscos_mo', '10', consortium, section='12')
        solidarity['clauses'].append(_section_text([labor]))
        rules.append(solidarity)
    else:
        safety = spans['12'][1]
        sms = _rule('p3_checklist', 'd', safety, operation='reference_required')
        sms['required_reference'] = 'Avaliação de riscos e requisitos de SMS aplicáveis à execução no LABRH. O edital descreve verificações de segurança dos equipamentos.'
        rules.append(sms)
        for key, related_clause, reference in (
            ('2', spans['13'][0], 'Regra que delimite quem pode dirigir e dar ordens à equipe durante o atendimento no LABRH.'),
            ('5', safety, 'Avaliação de riscos do atendimento no LABRH e definição de quem fornece os EPIs ou uniformes aplicáveis.'),
            ('8', spans['8'][0], 'Cláusula que indique se há identificação nominal dos técnicos e em qual etapa.'),
            ('9', spans['12'][2], 'Regra que delimite a gestão da equipe e sua relação com os fiscais do contrato.'),
        ):
            rule = _rule('p4_riscos_mo', key, related_clause, operation='reference_required')
            rules.append({**rule, 'required_reference': reference})
    for key, reference in (
        ('3', 'Cláusula que confirme se há dedicação exclusiva da equipe.'),
        ('6', 'Regra aplicável ao controle da jornada individual da equipe.'),
        ('7', 'Documento que confirme a exigência ou dispensa de treinamento exclusivo.'),
    ):
        rule = _rule('p4_riscos_mo', key, spans['9'][0], operation='reference_required')
        rules.append({**rule, 'required_reference': reference})
    source_data = {'contract': contract, 'family': family, 'documents': documents,
                   'records': records, 'items_source': items_source}
    revision = sha256(json.dumps(source_data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    policy = AuditPolicy(contract=contract, family=family, source='Edital e documentos oficiais',
                         procedures=revision + '\n' + '\n'.join(rule['rule_quote'] for rule in rules), rules=rules)
    draft.update(source_revision=policy.digest, tender_basis={
        'policy': policy.model_dump(exclude_none=True),
        'global_service': global_service,
        'items': [{'itemNumber': f'6.{key}', 'unit': items[key]['unit'].text,
                   'quantity': items[key]['quantity'].text} for key in range(1, len(parcels) + 1)],
    })
    audit_tender_draft(draft, policy)
    return draft


def audit_tender_draft(draft, policy):
    basis = draft['tender_basis']
    packets = draft_review_packets(draft, global_service=basis['global_service'])
    working = {'content': {'sections': [{**row, 'status': 'complete'} for row in draft['et']['content']['sections']]}}
    apply_audit_policy(policy, working, packets)
    draft['opinions'] = packets


def render_public_tender_prose(draft, style):
    write_tender_prose(draft, style)
    audit_tender_draft(draft, AuditPolicy.model_validate(draft['tender_basis']['policy']))

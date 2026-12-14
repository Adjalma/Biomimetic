import json
import subprocess
import sys

import pytest
import torch

from kuma_native.contract_conversation import ContractConversation
from kuma_native.contract_intent import explicit_contract_route, explicit_gps_contract_route
from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import bind_gps_contract, gps_document_sha256, load_gps_contract
from kuma_native.gps_draft import load_gps_draft
from kuma_native.gps_pilot import GpsPilot
from tools.kuma_technical_draft import clauses


STAMP = '2026-12-12T12:00:00Z'
SOURCE = 'exportacao-gps-ficticia.json'


@pytest.fixture
def document():
    return {'id': 'contrato-ficticio', 'updated_at': STAMP, 'status': 'approved', 'document_type': 'ET',
            'content': {
                'sections': [
                    {'number': '11', 'status': 'complete', 'content': 'Aceite do item 1.1: laudo assinado.'},
                    {'number': '14', 'content': (
                        '14.2. O pagamento será efetuado no prazo de até 10 dias úteis '
                        'contados da liquidação da despesa.'
                    )},
                ],
                'ppuItems': [
                    {'itemNumber': '01', 'quantity': 4, 'unit': 'UN',
                     'sourceSection6Excerpt': 'Esta descrição da atividade não comprova o aceite.'},
                    {'itemNumber': '1.1', 'quantity': '1,5', 'unit': 'lote'},
                    {'itemNumber': '1.01', 'quantity': 2, 'unit': 'hora'},
                ],
            }}


def bind(document, *, stamp=STAMP):
    return bind_gps_contract({'document': document}, expected_id='contrato-ficticio',
                             expected_updated_at=stamp, source=SOURCE)


def test_bound_snapshot_keeps_exact_provenance_and_hierarchical_items(document):
    document['document_type'] = 'minuta_contratual'
    parts, snapshot = bind(document)
    header, items, _ = parts
    assert snapshot == {'id': 'contrato-ficticio', 'updated_at': STAMP, 'status': 'approved', 'source': SOURCE}
    assert items[1]['unit'].text == 'unidades'
    assert items['1.1']['quantity'].text == '1,5'
    assert items['1.01']['quantity'].text == '2'
    assert 'acceptance' not in items[1]
    assert items['1.1']['acceptance'].ref == '11'
    assert header['payment'].source == SOURCE and header['payment'].ref == '14.2'
    assert header['payment'].page is None

    class Generator:
        def generate(self, prompt, limit):
            return ('O item [I] prevê [Q].' if 'Quantidade e unidade' in prompt
                    else 'O aceite do item [I] exige [A].')

    def route(_, question):
        return torch.tensor([0., 0., 10., 0., 0.] if 'uant' in question else [0., 10., 0., 0., 0.])

    chat = ContractConversation('', None, lambda x: x, Generator(), evidence_parts=parts, featurizer=route)
    assert chat.answer('Qual a quantidade do item 1.1?')['answer'] == 'O item 1.1 prevê 1,5 lotes.'
    assert chat.answer('Qual é o aceite desse item?')['evidence']['A']['ref'] == '11'
    assert chat.answer('Qual a quantidade do item 1.01?')['answer'] == 'O item 1.01 prevê 2 horas.'
    assert chat.answer('Qual a quantidade do item 1.2?')['reason'] == 'item_not_found'
    assert chat.answer('Quantos lotes têm os itens 1.1 e 1.01?')['reason'] == 'ambiguous_item'


def test_pilot_reads_location_and_execution_period_from_the_same_sections_as_the_draft(tmp_path, document):
    document['content']['sections'] += [
        {'number': '2', 'content': 'Local de execução: depósito anterior.\nPrazo de execução: 12 dias.'},
        {'number': '5.1', 'content': 'Local de execução: oficina fictícia.'},
        {'number': '6.2', 'content': 'Item 1.1: Serviço: revisão; Unidade: lote; Quantidade: 4'},
        {'number': '9.2', 'content': 'Prazo de execução: 28 dias úteis a partir da ordem de serviço.'},
    ]
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    _, _, draft = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP)
    header, _, _ = bind(document)[0]
    assert (header['location'].text, header['location'].ref) == ('oficina fictícia', '5.1')
    assert (header['deadline'].text, header['deadline'].ref) == ('28 dias úteis a partir da ordem de serviço', '9.2')
    assert header['location'].quote == draft['1.1']['location']['quote']
    assert header['deadline'].quote == draft['1.1']['period']['quote']
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    place = pilot.answer(document['id'], STAMP, 'Onde será executado o serviço?')
    assert place['route'] == 'L' and place['mode'] == 'verified_excerpt'
    assert place['answer'] == 'O local de execução é oficina fictícia.'
    assert place['evidence'].keys() == {'L'}
    deadline = pilot.answer(document['id'], STAMP, 'Qual é o prazo de execução?')
    assert deadline['route'] == 'D' and deadline['evidence'].keys() == {'D'}
    assert deadline['evidence']['D']['text'] == '28 dias úteis a partir da ordem de serviço'
    assert explicit_gps_contract_route('Qual documento preciso para liberar o local de execução?') is None
    assert explicit_gps_contract_route('Qual é o local de execução e qual é o prazo?').route == 'LD'
    assert explicit_gps_contract_route('Qual é a vigência do contrato?').route == 'V'
    document['content']['sections'].append({'number': '5.2', 'content': 'Local de execução: outra oficina.'})
    assert 'location' not in bind(document)[0][0]
    disputed = pilot.answer(document['id'], STAMP, 'Onde será executado o serviço?')
    assert disputed['reason'] == 'evidence_missing' and 'evidence' not in disputed
    period = next(row for row in document['content']['sections'] if row['number'] == '9.2')
    period['content'] = 'Prazo de execução: a confirmar.'
    assert 'deadline' not in bind(document)[0][0]


def test_pilot_preserves_confirmed_scope_when_the_other_field_needs_review(document):
    location = {'number': '5', 'content': 'Local de execução: Sala de Conferência.'}
    period = {'number': '9.2', 'content': 'Prazo de execução: a confirmar.'}
    document['content']['sections'] += [location, period]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    question = 'Qual é o local de execução e qual é o prazo?'
    response = pilot.answer(document['id'], STAMP, question)
    assert (response['status'], response['reason'], response['route']) == ('review', 'evidence_missing', 'LD')
    assert response['evidence'].keys() == {'L'}
    assert response['evidence']['L']['quote'] == location['content']
    assert response['execution_scope_review']['D']['code'] == 'pending'
    assert 'Sala de Conferência' in response['answer'] and '9.2' in response['answer']

    competing_location = {'number': '5.1', 'content': 'Local de execução: Galpão Azul.'}
    document['content']['sections'].append(competing_location)
    period['content'] = 'Prazo de execução: vinte dias após a autorização.'
    response = pilot.answer(document['id'], STAMP, question)
    assert response['evidence'].keys() == {'D'}
    assert response['evidence']['D']['quote'] == period['content']
    review = response['execution_scope_review']['L']
    assert review['code'] == 'conflict'
    assert [span['quote'] for span in review['references']] == [location['content'], competing_location['content']]
    assert 'vinte dias' in response['answer'] and '5 e 5.1' in response['answer']
    individual = pilot.answer(document['id'], STAMP, 'Qual é o local de execução?')
    assert 'evidence' not in individual and individual['execution_scope_review'] == {'L': review}


def test_pilot_combines_explicit_execution_fields_and_contract_term(document):
    document['content']['sections'] += [
        {'number': '5', 'content': 'Local de execução: Sala de Conferência.'},
        {'number': '9', 'content': 'Prazo de execução: 20 dias úteis.'},
        {'number': '15', 'content': 'O prazo de vigência do contrato é de 12 meses contados da assinatura.'},
    ]
    pilot = GpsPilot(ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                          intent_resolver=explicit_gps_contract_route), lambda _: (document, SOURCE))

    def ask(question):
        return pilot.answer(document['id'], STAMP, question, expected_document_sha256=gps_document_sha256(document))

    question = 'Qual é o local de execução, qual é o prazo de execução e qual é a vigência contratual?'
    complete = ask(question)
    assert complete['status'] == 'answered' and complete['route'] == 'LDV'
    assert {role: span['ref'] for role, span in complete['evidence'].items()} == {'L': '5', 'D': '9', 'V': '15'}
    document['content']['sections'][-2]['content'] = 'Prazo de execução: a confirmar.'
    partial = ask(question)
    assert partial['status'] == 'review' and partial['evidence'].keys() == {'L', 'V'}
    assert partial['execution_scope_review']['D']['code'] == 'pending'
    document['content']['sections'][-1]['status'] = 'draft'
    partial = ask(question)
    assert partial['evidence'].keys() == {'L'} and 'cláusula contratual' in partial['answer']


@pytest.mark.parametrize(('question', 'expected'), (
    ('Em qual sala vamos trabalhar durante o prazo já estabelecido?', 'L'),
    ('Durante o prazo já confirmado, em qual instalação a equipe vai trabalhar?', 'L'),
    ('O prazo está definido. Em que sala vamos trabalhar?', 'L'),
    ('Com o local já definido, quantos dias a partir da ordem de serviço devem ser reservados?', 'D'),
    ('A sala foi confirmada. Qual é a duração prevista para a prestação?', 'D'),
    ('Em que sala vamos trabalhar durante o prazo da vigência e qual é o prazo de execução?', 'LD'),
    ('Qual é o local de execução e qual é o prazo?', 'LD'),
    ('Qual é o prazo de pagamento durante a execução?', 'P'),
    ('Onde protocolo a contestação durante o prazo previsto?', None),
))
def test_gps_router_distinguishes_requested_fields_from_context(question, expected):
    intent = explicit_gps_contract_route(question)
    assert (intent.route if intent else None) == expected


def test_pilot_distinguishes_context_assertions_from_requests_for_evidence(document):
    document['content']['sections'] += [
        {'number': '5', 'content': 'Local de execução: Oficina de Mapas.'},
        {'number': '9', 'content': 'Prazo de execução: 29 dias úteis após a autorização.'},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    queries = {
        'Sabendo que o prazo já foi registrado, em qual sala vamos trabalhar?': 'L',
        'O prazo já foi registrado. Onde vamos trabalhar?': 'L',
        'Qual é o prazo de execução se usarmos o endereço vigente da ET?': 'D',
        'A sala já está liberada. Qual duração foi estabelecida para a prestação?': 'D',
    }
    for question, route in queries.items():
        response = pilot.answer(document['id'], STAMP, question)
        assert response['status'] == 'answered' and response['route'] == route
        assert response['evidence'].keys() == {route}
    for question in ('Quem pode autorizar a troca de local durante o prazo previsto?',
                     'Onde arquivo o protocolo de contestação durante o prazo previsto?',
                     'Qual documento a equipe leva ao local de execução antes do prazo?',
                     'Qual documento eu devo levar ao local de execução antes do fim do prazo?',
                     'Que formulário preciso levar para o local de execução antes da vistoria?'):
        response = pilot.answer(document['id'], STAMP, question)
        assert (response['status'], response['reason']) == ('review', 'uncertain_question')
        assert 'evidence' not in response
    executed = pilot.answer(document['id'], STAMP, 'A sala está liberada. O item 1.1 já foi recebido?')
    assert executed['reason'] == 'execution_evidence_required' and 'evidence' not in executed
    assert explicit_gps_contract_route('O contrato ainda está vigente?').route == 'V'
    assert explicit_gps_contract_route('Até quando está vigente?').route == 'V'


def test_rejects_a_different_version_and_drafts(document):
    with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
        bind(document, stamp='2026-12-11T12:00:00Z')
    with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
        bind_gps_contract(document, expected_id='outro', expected_updated_at=STAMP, source=SOURCE)
    document['status'] = 'draft'
    with pytest.raises(DocumentReview, match='gps_document_unapproved'):
        bind(document)


def test_pilot_retrieves_reference_and_subcontracting_from_the_selected_et(document):
    sections = document['content']['sections']
    reference = 'Procedimento fictício CT-08, revisão 4, aplicável à demanda atual.'
    conditions = 'Permite subcontratar apenas a encadernação mediante autorização por escrito.'
    sections += [
        {'number': '2', 'content': 'Exemplo de referência fictícia CT-03, revisão 2.'},
        {'number': '3', 'status': 'complete', 'content': f'```\nExemplo CT-99\n```\n{reference}'},
        {'number': '3.1', 'status': 'draft', 'content': 'Proposta CT-08, revisão 5.'},
        {'number': '10.2', 'status': 'complete', 'content': conditions},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    version = (document['id'], STAMP)
    checksum = gps_document_sha256(document)
    revision = pilot.answer(*version, 'Qual revisão do procedimento consta na ET?', expected_document_sha256=checksum)
    assert (revision['status'], revision['route'], revision['evidence']['3']['quote']) == ('answered', 'ET-section', reference)
    assert 'revisão 4' in revision['answer'] and 'CT-99' not in repr(revision)
    allow = pilot.answer(*version, 'A ET permite subcontratação?')
    assert allow['evidence']['10.2']['quote'] == conditions and conditions in allow['answer']
    actual = pilot.answer(*version, 'A fiscalização já autorizou a subcontratação na prática?')
    assert actual['reason'] == 'execution_evidence_required' and 'evidence' not in actual
    assert pilot.answer(*version, 'Qual revisão do procedimento consta na ET?',
                        expected_document_sha256='0' * 64)['reason'] == 'gps_snapshot_mismatch'
    sections.append({'number': '10.2', 'content': 'Subcontratação totalmente vedada.'})
    conflict = pilot.answer(*version, 'A ET permite subcontratação?')
    assert (conflict['status'], conflict['reason']) == ('review', 'gps_conflicting_section')
    assert 'evidence' not in conflict


def test_pilot_quotes_an_explicit_et_subsection_without_the_neighboring_section(document):
    document['content']['sections'] += [
        {'number': '7', 'content': 'Requisitos gerais confirmados.'},
        {'number': '7.1', 'content': 'Resolução confirmada de 400 ppp.'},
        {'number': '7.10', 'content': 'Requisito técnico de uma etapa posterior.'},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    result = pilot.answer(document['id'], STAMP, 'Mostre a seção 7.1.')
    assert result['evidence']['7.1']['quote'] == 'Resolução confirmada de 400 ppp.'
    assert set(result['evidence']) == {'7.1'}


def test_pilot_binds_the_named_party_and_requests_the_procedure_for_impugnation(document):
    document['content']['sections'] += [
        {'number': '10', 'content': 'O transporte pode ser subcontratado com aprovação.'},
        {'number': '12', 'content': 'A contratada deve proteger as embalagens durante a entrega.'},
        {'number': '13', 'content': 'A Petrobras deve liberar a sala e fornecer a relação de volumes.'},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))

    def ask(question):
        return pilot.answer(document['id'], STAMP, question, expected_document_sha256=gps_document_sha256(document))

    assert set(ask('O que a prestadora precisa proteger na entrega?')['evidence']) == {'12'}
    assert set(ask('O que o contratante precisa disponibilizar para começar?')['evidence']) == {'13'}
    assert ask('O contratante já liberou a sala na prática?')['reason'] == 'execution_evidence_required'
    mixed = ask('Quais são as responsabilidades da contratada e as obrigações da tomadora?')
    assert mixed['reason'] == 'ambiguous_question_scope' and 'evidence' not in mixed
    procedure = ask('Onde posso protocolar a impugnação à cláusula de subcontratação?')
    assert procedure['reason'] == 'uncertain_question' and 'evidence' not in procedure
    assert 'edital' in procedure['answer'] and 'procedimento' in procedure['answer']
    assert set(ask('A ET permite subcontratação?')['evidence']) == {'10'}


def test_pilot_identifies_the_requested_reference_code_and_its_recorded_revision(document):
    row = 'Procedimento fictício CT-08, revisão 4, aplicável à demanda atual.'
    document['content']['sections'] += [
        {'number': '3', 'content': row + '\nProcedimento CT-080, revisão 12.'},
        {'number': '3.1', 'status': 'draft', 'content': 'Procedimento CT-08, revisão 7.'},
        {'number': '3.2', 'content': 'Procedimento CT-09, revisão a confirmar.'},
        {'number': '3.3', 'content': '```\nProcedimento CT-08, revisão 99.\n```'},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))

    def ask(question, **options):
        return pilot.answer(document['id'], STAMP, question, **options)

    answer = ask('Qual revisão do procedimento CT-08 consta na ET?')
    assert answer['evidence']['3']['quote'] == row and 'CT-080' not in answer['answer']
    for code in ('CT-09', 'CT-088'):
        missing = ask(f'Qual revisão do procedimento {code} consta na ET?')
        assert missing['reason'] == 'evidence_missing' and 'evidence' not in missing
    external = ask('Qual revisão vigente no catálogo do procedimento CT-08 devo usar na ET?')
    assert external['reason'] == 'uncertain_question' and 'evidence' not in external
    document['content']['sections'].append({'number': '3.4', 'content': 'Procedimento CT-08, revisão 6.'})
    conflict = ask('Qual revisão do procedimento CT-08 consta na ET?')
    assert conflict['reason'] == 'gps_et_reference_revision_ambiguous' and 'evidence' not in conflict
    assert [(span['ref'], span['quote']) for span in conflict['conflicting_references']] == [
        ('3', row), ('3.4', 'Procedimento CT-08, revisão 6.')]
    assert 'seções 3 e 3.4' in conflict['answer']
    focus = conflict['followup']
    assert ask('3', followup=focus)['evidence']['3']['quote'] == row
    assert ask('3.4', followup=focus)['evidence']['3.4']['quote'] == 'Procedimento CT-08, revisão 6.'
    unused = ask('3.2', followup=focus)
    assert unused['reason'] == conflict['reason'] and unused['followup'] == focus
    document['content']['sections'][-1]['content'] = 'Procedimento CT-08, revisão 7.'
    assert ask('3.4', followup=focus)['reason'] == 'gps_snapshot_mismatch'
    document['content']['sections'][-1]['content'] = 'Procedimento CT-08, revisão 6.'
    resolved = ask('Qual revisão do procedimento CT-08 consta na seção 3.4?')
    assert resolved['evidence']['3.4']['quote'] == 'Procedimento CT-08, revisão 6.'


def test_pilot_answers_a_defined_et_term_with_its_own_quote(document):
    document['content']['sections'] += [
        {'number': '4', 'content': 'Estojo é a caixa de guarda. Lote é o conjunto de peças.'},
        {'number': '4.1', 'status': 'draft', 'content': 'Estojo é a embalagem de transporte.'},
        {'number': '4.2', 'content': '```\nEstojo é uma definição de exemplo.\n```'},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    def ask(question):
        return pilot.answer(document['id'], STAMP, question)

    answer = ask('O que significa “estojo” na ET?')
    assert answer['evidence']['4']['quote'] == 'Estojo é a caixa de guarda.'
    assert 'conjunto de peças' not in answer['answer']
    missing = ask('Qual é o significado de estojo vedado na ET?')
    assert missing['reason'] == 'evidence_missing' and 'evidence' not in missing
    document['content']['sections'].append({'number': '4.3', 'content': 'Estojo é a caixa para transporte.'})
    conflict = ask('O que significa estojo na ET?')
    assert conflict['reason'] == 'gps_et_definition_ambiguous' and 'evidence' not in conflict
    assert [span['ref'] for span in conflict['conflicting_references']] == ['4', '4.3']
    assert 'seções 4 e 4.3' in conflict['answer']
    choice = pilot.answer(document['id'], STAMP, 'na seção 4.3', followup=conflict['followup'])
    assert choice['evidence']['4.3']['quote'] == 'Estojo é a caixa para transporte.'
    resolved = ask('O que significa estojo na seção 4.3?')
    assert resolved['evidence']['4.3']['quote'] == 'Estojo é a caixa para transporte.'


def test_pilot_requires_execution_evidence_for_measured_quantities(document):
    scope = 'Item 1.1: Serviço: conferência cartográfica; Unidade: lote; Quantidade: 4'
    criterion = ('Medição do item 1.1: Unidade: lote; Evento: entrega concluída; Evidência: ficha de conferência; '
                 'Aceite: assinatura da fiscalização')
    document['content']['sections'] = [{'number': '6', 'content': scope}, {'number': '11', 'content': criterion}]

    class Writer:
        def generate(self, prompt, limit):
            return 'O aceite do item [I] exige [A].' if 'Comprovante' in prompt else 'O item [I] prevê [Q].'

    chat = ContractConversation('', None, lambda value: value, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route,
                                featurizer=lambda *_: torch.tensor([0., 0., 10., 0., 0.]))
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    identity = document['id'], STAMP
    for question in ('Quantas unidades do item 1.1 já foram medidas?',
                     'Quando mediram o item 1.1?', 'Já mediram o item 1.1?',
                     'O item 1.1 foi medido hoje?', 'Quantas entregas a fiscalização mediu no item 1.1?',
                     'Qual foi a quantidade medida no item 1.1?', 'Já deram baixa no item 1.1?',
                     'O fiscal deu o aceite?', 'Quantos lotes passaram na medição do item 1.1?',
                     'O valor caiu ou ainda está pendente?', 'Já consta o pagamento no sistema?',
                     'O item 1.1 foi aprovado pela fiscalização?', 'Quantos lotes foram entregues no item 1.1?',
                     'Quantos lotes já fizeram no item 1.1?', 'Quantos lotes falta entregar no item 1.1?'):
        result = pilot.answer(*identity, question)
        assert result['reason'] == 'execution_evidence_required' and 'evidence' not in result
    planned = pilot.answer(*identity, 'Qual quantidade está prevista na ET para o item 1.1?')
    assert planned['evidence']['quantity']['quote'] == scope
    assert planned['quantity_basis'] == 'et_scope' and planned['answer'] == 'A ET prevê 4 lotes para o item 1.1.'
    conditional = pilot.answer(*identity, 'Se já entregaram parte, quantos lotes a ET prevê para o item 1.1?')
    assert conditional['answer'] == planned['answer']
    rule = pilot.answer(*identity, 'Qual evidência de aceite está prevista para o item 1.1?')
    assert rule['evidence']['A']['quote'] == criterion


def test_pilot_describes_the_measurement_rule_with_the_event_and_original_evidence(document):
    criterion = ('Medição do item 1.1: Unidade: lote; Evento: conclusão da entrega; Evidência: ficha de inventário; '
                 'Aceite: conferência assinada pela fiscalização')
    document['content']['sections'] = [
        {'number': '6', 'content': 'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 4'},
        {'number': '11.2', 'content': criterion},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    question = 'Como será medido o item 1.1?'
    response = pilot.answer(document['id'], STAMP, question)
    assert response['status'] == 'answered' and response['route'] == 'IM'
    assert response['evidence']['event']['quote'] == criterion
    assert {field: span['text'] for field, span in response['evidence'].items()} == {
        'unit': 'lote', 'event': 'conclusão da entrega', 'evidence': 'ficha de inventário',
        'acceptance': 'conferência assinada pela fiscalização',
    }
    assert all(span['ref'] == '11.2' and span['text'] in response['answer'] for span in response['evidence'].values())
    document['content']['sections'][1]['content'] = criterion.replace('conclusão da entrega', 'a confirmar')
    response = pilot.answer(document['id'], STAMP, question)
    assert response['status'] == 'review' and response['measurement_review']['pending_fields'] == ['event']
    assert 'evento de medição' in response['answer'] and response['mode'] == 'verified_partial_excerpt'
    assert set(response['evidence']) == {'unit', 'evidence', 'acceptance'}
    document['content']['sections'][1]['content'] = criterion.replace('ficha de inventário', 'a confirmar')
    response = pilot.answer(document['id'], STAMP, question)
    assert response['status'] == 'review' and response['measurement_review']['pending_fields'] == ['evidence']
    assert set(response['evidence']) == {'unit', 'event', 'acceptance'}
    assert response['evidence']['event']['ref'] == '11.2'
    assert 'conclusão da entrega' in response['answer'] and 'evidência de medição' in response['answer']


def test_pilot_keeps_each_measurement_with_its_own_item_and_revision(document):
    document['content']['sections'] = [
        {'number': '6', 'content': ('Item 1.1: Serviço: revisão; Unidade: lote; Quantidade: 4\n'
                                    'Item 1.2: Serviço: vistoria; Unidade: hora; Quantidade: 7')},
        {'number': '11.2', 'content': ('Medição do item 1.1: Unidade: lote; Evento: entrega; Evidência: ficha; Aceite: assinatura\n'
                                       'Medição do item 1.2: Unidade: hora; Evento: conclusão; Evidência: laudo; Aceite: validação')},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    identity = document['id'], STAMP
    question = 'Quais são os critérios de medição dos itens 1.1 e 1.2?'
    original = pilot.answer(*identity, question)
    assert original['status'] == 'answered' and original['route'] == 'IM-list'
    assert [row['evidence']['evidence']['text'] for row in original['items']] == ['ficha', 'laudo']
    repeated = pilot.answer(*identity, 'Como serão medidos esses dois itens?', followup=original['followup'])
    assert repeated['items'] == original['items']
    section = document['content']['sections'][1]
    section['content'] = section['content'].replace('Evento: conclusão', 'Evento: a definir')
    stale = pilot.answer(*identity, 'Como serão medidos esses dois itens?', followup=original['followup'])
    assert stale['reason'] == 'which_items'
    partial = pilot.answer(*identity, question)
    assert partial['status'] == 'review'
    assert partial['items'][0]['answer'] == original['items'][0]['answer']
    assert partial['items'][1]['measurement_review']['pending_fields'] == ['event']
    assert 'evento de medição' in partial['answer'] and 'followup' not in partial


def test_duplicate_item_requests_review_even_with_leading_zero(document):
    document['document_type'] = 'PPU'
    document['content']['ppuItems'].append({'itemNumber': '1', 'quantity': 6, 'unit': 'unidades'})
    with pytest.raises(DocumentReview, match='gps_duplicate_item'):
        bind(document)


def test_accepts_persisted_gps_field_aliases_and_rejects_disagreement(document):
    document['document_type'] = 'planilha_precos'
    content = document['content']
    content['ppu_items'] = content.pop('ppuItems')
    first = content['ppu_items'][0]
    first['item_number'] = first.pop('itemNumber')
    (_, items, _), _ = bind(document)
    assert items[1]['quantity'].text == '4'
    content['ppuItems'] = [{'itemNumber': '1', 'quantity': 100, 'unit': 'UN'}]
    with pytest.raises(DocumentReview, match='gps_conflicting_fields'):
        bind(document)


def test_reads_manual_gps_export_with_named_sections_and_estimated_quantities(document):
    document['document_type'] = 'PPU'
    content=document['content']
    rows=content.pop('ppuItems')
    for row in rows:
        row['estimatedQuantity']=row.pop('quantity')
    content['collectedPPUItems']=rows
    section=content.pop('sections')[0]
    section.pop('number')
    content['collectedSections']={'measurement':section}
    (_, items, _), _=bind(document)
    assert items['1.1']['quantity'].text=='1,5'
    assert items['1.1']['acceptance'].ref=='11'
    rows[1]['quantity']='2,5'
    with pytest.raises(DocumentReview,match='gps_conflicting_fields'):
        bind(document)


def test_rejects_sections_when_name_and_number_disagree(document):
    content=document['content']
    content.pop('sections')
    content['collectedSections']={'measurement':{'number':'9','content':'texto fictício'}}
    with pytest.raises(DocumentReview,match='gps_conflicting_section'):
        bind(document)


def test_et_uses_approved_scope_instead_of_embedded_ppu_draft(document):
    document['content']['sections'].append({'number':'6.3','status':'complete','content':(
        'Item 1.1: Serviço: aula de ensaio; Unidade: TURMA; Quantidade: 8'
    )})
    (_,items,_),_=bind(document)
    assert set(items)=={'1.1'}
    assert items['1.1']['quantity'].text=='8' and items['1.1']['quantity'].ref=='6.3'
    assert items['1.1']['unit'].text=='turmas'


@pytest.mark.parametrize('scope', [None, {'status': 'pending'}, {'status': 'approved', 'fenced': True}])
def test_pilot_requires_section_6_evidence_when_an_et_contains_ppu_rows(document, scope):
    if scope is not None:
        line = 'Item 1.1: Serviço: inventário; Unidade: lote; Quantidade: 8'
        content = f'```\n{line}\n```' if scope.get('fenced') else line
        document['content']['sections'].append({'number': '6', 'status': scope['status'], 'content': content})
    document['content']['sections'].append({'number': '5', 'content': 'Local de execução: oficina fictícia.'})
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    for question in ('Qual a quantidade prevista para o item 1.1?', 'Qual a evidência de aceite do item 1.1?'):
        result = pilot.answer(document['id'], STAMP, question)
        assert (result['status'], result['reason']) == ('review', 'gps_et_scope_unavailable')
        assert 'seção 6' in result['answer'] and not {'evidence', 'followup'} & result.keys()
    place = pilot.answer(document['id'], STAMP, 'Onde será executado o serviço?')
    assert place['evidence']['L']['text'] == 'oficina fictícia'


def test_pilot_requires_the_document_named_in_a_quantity_request(document):
    document['content']['sections'].append({'number': '6', 'content': (
        'Item 1.1: Serviço: inventário; Unidade: lote; Quantidade: 8'
    )})
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    for kind, question, required in (
        ('ET', 'Qual a quantidade prevista na PPU para o item 1.1?', 'PPU'),
        ('ET', 'Quantos lotes estão previstos pro item 1.1 na PPU?', 'PPU'),
        ('ET', 'Quantos lotes a PPU propõe para o item 1.1?', 'PPU'),
        ('planilha_precos', 'Quantos lotes a ET exige para o item 1.1?', 'ET'),
        ('planilha_precos', 'Qual o quantitativo do item 1.1 na especificação técnica?', 'ET'),
        ('planilha_precos', 'Qual o total previsto na ET para o item 1.1?', 'ET'),
    ):
        document['document_type'] = kind
        result = pilot.answer(document['id'], STAMP, question)
        assert result['reason'] == 'gps_quantity_source_mismatch' and required in result['answer']
        assert not {'evidence', 'followup'} & result.keys()
    for question in ('Compare a quantidade do item 1.1 na ET e na PPU.',
                     'Qual a diferença de quantidade do item 1.1 entre a PPU e a ET?'):
        result = pilot.answer(document['id'], STAMP, question)
        assert result['reason'] == 'gps_quantity_pair_required' and 'evidence' not in result


def test_pilot_requests_commercial_evidence_for_prices(document):
    document['document_type'] = 'PPU'
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    for question in ('Quanto custa o item 1.1?', 'Qual o preço por unidade?',
                     'Qual a quantidade e qual o preço do item 1.1?'):
        result = pilot.answer(document['id'], STAMP, question)
        assert result['reason'] == 'gps_commercial_evidence_required' and 'evidence' not in result
    paid = pilot.answer(document['id'], STAMP, 'O valor total da fatura do item 1.1 já caiu?')
    assert paid['reason'] == 'execution_evidence_required' and 'evidence' not in paid


def test_pilot_keeps_item_units_in_a_partially_convertible_quantity_list(document):
    document['document_type'] = 'PPU'
    class Writer:
        def generate(self, prompt, limit):
            return 'O item [I] prevê [Q].'

    chat = ContractConversation('', None, None, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    result = pilot.answer(document['id'], STAMP, 'Liste as quantidades previstas em horas dos itens 1.1 e 1.01.')
    assert result['reason'] == 'some_items_require_review' and 'followup' not in result
    first, second = result['items']
    assert first['reason'] == 'gps_quantity_unit_conversion_required'
    assert first['evidence']['unit']['text'] == 'lotes' and '1,5 lotes' in first['answer']
    assert second['status'] == 'answered' and second['evidence']['unit']['text'] == 'horas'
    assert '2 horas' in result['answer'] and '1,5 horas' not in result['answer']


def test_pilot_requests_equivalence_for_explicit_metric_and_imperial_units(document):
    document['document_type'] = 'PPU'
    entry = next(row for row in document['content']['ppuItems'] if row['itemNumber'] == '1.1')
    entry.update(unit='kg', quantity='1,5')

    class Writer:
        def generate(self, prompt, limit):
            return 'O item [I] prevê [Q].'

    chat = ContractConversation('', None, None, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    for question in ('Quantos gramas a PPU prevê para o item 1.1?',
                     'Qual a quantidade prevista em toneladas do item 1.1 na PPU?',
                     'Qual o quantitativo em libras do item 1.1 na PPU?'):
        result = pilot.answer(document['id'], STAMP, question)
        assert result['reason'] == 'gps_quantity_unit_conversion_required'
        assert result['evidence']['unit']['quote'] == 'kg' and '1,5 kg' in result['answer']
        assert 'equivalência documentada' in result['answer']
    result = pilot.answer(document['id'], STAMP, 'Quantos quilogramas a PPU prevê para o item 1.1?')
    assert result['status'] == 'answered' and result['evidence']['unit']['text'] == 'kg'


def test_pilot_sums_only_confirmed_quantities_with_the_same_unit(document):
    document['document_type'] = 'PPU'
    document['content']['ppuItems'].append({'itemNumber': '1.2', 'quantity': '2,75', 'unit': 'lotes'})
    document['content']['ppuItems'].append({'itemNumber': '1.2.1', 'quantity': '2', 'unit': 'lotes'})

    class Writer:
        def generate(self, prompt, limit):
            return 'O item [I] prevê [Q].'

    chat = ContractConversation('', None, None, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    def ask(items):
        return pilot.answer(document['id'], STAMP, f'Some as quantidades previstas dos itens {items} na PPU.')

    result = ask('1.1 e 1.2')
    assert result['quantity_total'] == {'text': '4,25 lotes', 'items': ['1.1', '1.2']}
    assert '4,25 lotes' in result['answer'] and len(result['items']) == 2
    mixed = ask('1.01 e 1.2')
    assert mixed['reason'] == 'gps_quantity_sum_unit_mismatch'
    assert not {'quantity_total', 'followup'} & mixed.keys()
    assert '2 horas' in mixed['answer'] and '2,75 lotes' in mixed['answer']
    absent = ask('1.1 e 1.99')
    assert absent['reason'] == 'some_items_require_review' and 'quantity_total' not in absent
    repeated = ask('1.2 e 1.2.1')
    assert repeated['reason'] == 'gps_quantity_sum_overlapping_items'
    assert not {'quantity_total', 'followup'} & repeated.keys()
    for question in ('Some as quantidades previstas do item 1.1 ao 1.2 na PPU.',
                     'Some as quantidades previstas dos itens 1.1–1.2 na PPU.'):
        item_range = pilot.answer(document['id'], STAMP, question)
        assert item_range['reason'] == 'gps_quantity_sum_needs_items'
        assert not {'quantity_total', 'followup'} & item_range.keys()


def test_only_the_ambiguous_fields_are_withheld(document):
    document['document_type'] = 'minuta_contratual'
    document['content']['sections'].append(
        {'number': '11.2', 'content': 'Aceite do item 1.1: termo eletrônico.'})
    document['content']['sections'].append(
        {'number': '14.3', 'content': (
            'O pagamento será efetuado no prazo de até 20 dias úteis contados da liquidação da despesa.'
        )})
    document['content']['ppuItems'][2]['quantity'] = '1.000'
    (header, items, _), _ = bind(document)
    assert 'payment' not in header
    assert 'acceptance' not in items['1.1']
    assert items['1.1']['quantity'].text == '1,5'
    assert 'quantity' not in items['1.01']


def test_excludes_pending_and_empty_acceptance(document):
    document['document_type'] = 'minuta_contratual'
    document['content']['sections'] = [
        {'number': '11', 'content': 'Aceite do item 1.1:\nRelatório de uma demanda diferente.'},
        {'number': '12', 'status': 'pending', 'content': 'Aceite do item 1.1: ficha em rascunho.'},
    ]
    (_, items, _), _ = bind(document)
    assert 'acceptance' not in items['1.1']


def test_invalid_export_and_revision_mismatch_before_model_load(document, tmp_path):
    path = tmp_path/'revisao.json'
    path.write_bytes(b'invalid json')
    with pytest.raises(DocumentReview, match='gps_invalid_document'):
        load_gps_contract(path, expected_id='contrato-ficticio', expected_updated_at=STAMP)
    path.write_text(json.dumps(document), encoding='utf-8')
    absent = str(tmp_path/'unused.pt')
    run = subprocess.run(
        [sys.executable, '-m', 'tools.kuma_contract_chat', str(path), absent, absent, absent,
         '--gps-revision', 'contrato-ficticio', '2026-12-11T12:00:00Z', 'Qual a quantidade do item 1.1?'],
        text=True, capture_output=True, check=True,
    )
    answer, = json.loads(run.stdout)
    assert answer['status'] == 'review' and answer['reason'] == 'gps_snapshot_mismatch'
    assert 'evidence' not in answer


@pytest.mark.parametrize(('question', 'route'), [
    ('Qual a diferença entre o recebimento provisório e o definitivo?', 'TR'),
    ('Compare o recebimento definitivo com o ateste inicial.', 'TR'),
    ('Depois do recebimento provisório, qual prova encerra o definitivo?', 'R'),
    ('Qual prazo para pagar depois da conclusão do recebimento definitivo?', 'P'),
    ('No aceite inicial, qual prova de chegada fica registrada?', 'T'),
    ('Qual o prazo para pagar no primeiro mês durante a vigência do ajuste?', 'P'),
    ('Qual a vigência mesmo com pagamento em análise?', 'V'),
])
def test_intent_resolves_comparisons_without_confusing_antecedent(question, route):
    assert explicit_contract_route(question).route == route


def test_intent_can_require_other_sources_or_separate_contract_questions():
    assert explicit_contract_route('A caixa chegou ontem?').review == 'execution_evidence_required'
    assert explicit_contract_route('Os equipamentos chegaram ontem?').review == 'execution_evidence_required'
    assert explicit_contract_route('Qual a garantia da TV da minha casa?').review == 'outside_contract_scope'
    assert explicit_contract_route('Qual o prazo de pagamento e qual a vigência?').review == 'ambiguous_question_scope'


def test_explicit_list_compares_scoped_quantities_without_carrying_a_previous_item(document):
    document['document_type'] = 'PPU'
    parts, _ = bind(document)

    class Writer:
        def generate(self, prompt, limit):
            return 'O item [I] prevê [Q].'

    chat = ContractConversation('', None, lambda x: x, Writer(), evidence_parts=parts,
                                featurizer=lambda *_: torch.tensor([0., 0., 10., 0., 0.]),
                                intent_resolver=explicit_contract_route)
    result = chat.answer('Liste as quantidades previstas para os itens 1.01 e 1.1 na PPU.')
    assert result['status'] == 'answered'
    assert result['answer'] == 'O item 1.01 prevê 2 horas. O item 1.1 prevê 1,5 lotes.'
    assert [row['evidence']['quantity']['ref'] for row in result['items']] == [
        'Item 1.01 / quantidade', 'Item 1.1 / quantidade',
    ]
    assert chat.last_item is None
    assert chat.answer('E quais as quantidades dos itens 1.01 e 1.1?')['reason'] == 'ambiguous_item'
    natural=chat.answer('Quais são as quantidades previstas para os itens 1.1, 1.01 e 1 da PPU?')
    assert [row['item'] for row in natural['items']]==['1.1','1.01','1']
    assert chat.answer('Quais são as quantidades previstas para os itens 1.1 e 1.01 e qual o aceite?')[
        'reason']=='ambiguous_item'

    partial = chat.answer('Liste as quantidades previstas para os itens 1.1 e 1.2.')
    assert partial['reason'] == 'some_items_require_review'
    assert partial['items'][0]['answer'] == 'O item 1.1 prevê 1,5 lotes.'
    assert partial['items'][1]['reason'] == 'item_not_found'


def test_draft_places_gps_conflicts_and_missing_fields_in_review(document, tmp_path):
    document['content']['sections'].extend((
        {'number': '5', 'content': 'Local de execução: Oficina fictícia.'},
        {'number': '9', 'content': 'Período de execução: turno da manhã.'},
        {'number': '6.2', 'content': (
            'Item 1.1: Serviço: inspeção; Unidade: lotes; Quantidade: 12\n'
            'Item 1.01: Serviço: calibração; Unidade: unidades; Quantidade: 1.000'
        )},
    ))
    export = tmp_path/'draft.json'
    export.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
    data, snapshot, evidence = load_gps_draft(export, expected_id='contrato-ficticio', expected_updated_at=STAMP)
    _, pending = clauses(data)
    assert snapshot['updated_at'] == STAMP
    assert pending == {'1.1': [], '1.01': ['quantity_or_unit', 'measurement_evidence']}
    assert evidence['1.1']['quantity']['ref'] == '6.2' and evidence['1.1']['acceptance']['ref'] == '11'
    document['content']['sections'].append({'number': '5.1', 'content': 'Local de execução: Sala distinta.'})
    export.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
    data, _, _ = load_gps_draft(export, expected_id='contrato-ficticio', expected_updated_at=STAMP)
    _, pending = clauses(data)
    assert pending['1.1'] == ['location']


def test_draft_rejects_changed_et_before_opening_weights(document, tmp_path):
    section = {'number': '6', 'content': 'Item 1.1: Serviço: vistoria; Unidade: lote; Quantidade: 12'}
    document['content']['sections'].append(section)
    fingerprint = gps_document_sha256(document)
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    draft, snapshot, _ = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP,
                                       expected_document_sha256=fingerprint)
    assert draft['items'][0]['quantity'] == '12'
    assert snapshot['document_sha256'] == fingerprint
    section['content'] = section['content'].replace('12', '13')
    path.write_text(json.dumps(document), encoding='utf-8')
    absent = str(tmp_path / 'unused.pt')
    command = [sys.executable, '-m', 'tools.kuma_technical_draft', str(path), absent, absent, absent,
               '--threads', '1', '--gps-revision', document['id'], STAMP, '--gps-sha256', fingerprint]
    response = json.loads(subprocess.check_output(command, text=True))
    assert response == {'status': 'review', 'reason': 'gps_snapshot_mismatch'}


def test_draft_keeps_a_pending_unit_out_of_quantity_wording(document, tmp_path):
    document['content']['sections'].append({
        'number': '6', 'content': 'Item 1.1: Serviço: vistoria; Unidade: a confirmar; Quantidade: 12',
    })
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    draft, _, evidence = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP)
    tasks, pending = clauses(draft)
    assert pending['1.1'] == ['location', 'period', 'quantity_or_unit']
    assert 'unit' not in evidence['1.1']
    assert all(task.group != 1 for task in tasks)


def test_persistent_pilot_uses_followup_only_for_the_same_document_and_revision(document):
    document['document_type'] = 'PPU'
    class Writer:
        def generate(self, prompt, limit):
            return 'O item [I] prevê [Q].'

    from copy import deepcopy
    other = deepcopy(document)
    other['id'] = 'documento-distinto'
    other['content']['ppuItems'][1]['quantity'] = 42
    records = {row['id']:row for row in (document,other)}
    calls = []

    def read(identifier):
        calls.append(identifier)
        return records[identifier], identifier+'.json'

    chat = ContractConversation('', None, lambda x:x, Writer(), evidence_parts=({}, {}, []),
                                featurizer=lambda *_:torch.tensor([0.,0.,10.,0.,0.]))
    pilot = GpsPilot(chat,read)
    first = pilot.answer(document['id'],STAMP,'Qual a quantidade do item 1.1?')
    assert first['answer']=='O item 1.1 prevê 1,5 lotes.'
    context=first['followup']
    same=pilot.answer(document['id'],STAMP,'Qual a quantidade desse item?',followup=context)
    assert same['answer']==first['answer'] and same['evidence']==first['evidence']
    crossed=pilot.answer(other['id'],STAMP,'Qual a quantidade dessa linha?',followup=context)
    assert crossed['reason']=='which_item'
    explicit=pilot.answer(other['id'],STAMP,'Qual a quantidade do item 1.1?')
    assert explicit['answer']=='O item 1.1 prevê 42 lotes.'
    older=pilot.answer(other['id'],'2026-12-11T12:00:00Z','Qual a quantidade do item 1.1?')
    assert older['reason']=='gps_snapshot_mismatch' and 'followup' not in older
    document['content']['ppuItems'][1]['quantity']=51
    changed=pilot.answer(document['id'],STAMP,'Qual a quantidade desse item?',followup=context)
    assert changed['reason']=='which_item' and changed['document']['document_sha256']!=context['document_sha256']
    assert chat.last_item is None and chat.parts==({}, {}, [])
    assert calls==[document['id'],document['id'],other['id'],other['id'],other['id'],document['id']]
    expected = changed['document']['document_sha256']
    question = 'Qual a quantidade do item 1.1?'
    pinned = pilot.answer(document['id'], STAMP, question, expected_document_sha256=expected)
    assert pinned['answer'] == 'O item 1.1 prevê 51 lotes.'
    assert pinned['document']['document_sha256'] == expected
    stale = pilot.answer(document['id'], STAMP, question, expected_document_sha256=context['document_sha256'])
    assert (stale['status'], stale['reason']) == ('review', 'gps_snapshot_mismatch')
    assert not {'evidence', 'document', 'followup'} & stale.keys()
    before = list(calls)
    invalid = pilot.answer(document['id'], STAMP, question, expected_document_sha256='')
    assert (invalid['status'], invalid['reason']) == ('review', 'gps_invalid_request')
    assert calls == before


def test_pilot_requires_a_new_reference_after_the_only_item_changes_revision(document):
    document['content']['sections'] = [
        {'number': '6', 'content': 'Item 1.1: Serviço: inventário; Unidade: lote; Quantidade: 8'},
        {'number': '11', 'content': ('Medição do item 1.1: Unidade: lote; Evento: entrega; '
                                    'Evidência: ficha A; Aceite: validação')},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    identity = document['id'], STAMP
    explicit = 'Qual é o critério de medição do item 1.1?'
    implicit = 'Qual é o critério de medição desse item?'
    original = pilot.answer(*identity, explicit)
    context = original['followup']
    same = pilot.answer(*identity, implicit, followup=context)
    assert same['status'] == 'answered' and same['evidence'] == original['evidence']
    line = 'Qual é o critério de medição dessa linha?'
    assert pilot.answer(*identity, line, followup=context)['evidence'] == original['evidence']
    unbound = pilot.answer(*identity, line)
    assert unbound['reason'] == 'which_item' and not {'evidence', 'followup'} & unbound.keys()
    section = document['content']['sections'][1]
    section['content'] = section['content'].replace('ficha A', 'ficha B')
    for previous in (None, context):
        result = pilot.answer(*identity, implicit, followup=previous)
        assert result['reason'] == 'which_item' and not {'evidence', 'followup'} & result.keys()
    renewed = pilot.answer(*identity, explicit, followup=context)
    assert renewed['evidence']['evidence']['text'] == 'ficha B'
    assert renewed['followup']['document_sha256'] != context['document_sha256']


def test_draft_uses_verified_measurement_rows_and_leaves_table_or_text_pending(tmp_path, document):
    approved = '| ficha de inventário | 1.1 | revisão assinada | conclusão | lote |'
    document['content']['sections'] = [
        {'number': '5', 'content': 'Local de execução: Oficina fictícia.'},
        {'number': '6', 'content': '\n'.join(
            f'Item 1.{index}: Serviço: vistoria de ensaio; Unidade: lote; Quantidade: {index}'
            for index in range(1, 5)
        )},
        {'number': '9', 'content': 'Período de execução: primeiro turno.'},
        {'number': '11', 'content': '\n'.join((
            '| Evidência | Item | Aceite | Evento | Unidade |',
            '| --- | --- | --- | --- | --- |',
            approved,
            '| ficha de revisão | 1.2 | a confirmar | conclusão | lote |',
            'Aceite do item 1.2: recibo de vistoria antigo',
            'Aceite do item 1.3: a confirmar.',
            'Aceite do item 1.4: termo de entrega assinado',
        ))},
    ]
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    draft, _, evidence = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP)
    _, pending = clauses(draft)
    assert pending == {'1.1': [], '1.2': ['measurement_evidence'], '1.3': ['measurement_evidence'], '1.4': []}
    assert evidence['1.1']['acceptance']['quote'] == approved
    assert evidence['1.4']['acceptance']['text'] == 'termo de entrega assinado'
    (_, items, _), _ = bind(document)
    assert all('acceptance' not in items[key] for key in ('1.2', '1.3'))


def test_pilot_keeps_the_exact_item_group_for_plural_acceptance_followups(document):
    class Writer:
        def generate(self, prompt, limit):
            if 'Comprovante de aceite' in prompt:
                return 'O aceite do item [I] exige [A].'
            return 'O item [I] prevê [Q].'

    measurement = document['content']['sections'][0]
    measurement['content'] += '\nAceite do item 1.01: registro de calibração'
    document['content']['sections'].append({'number': '6', 'content': (
        'Item 1: Serviço: revisão; Unidade: unidade; Quantidade: 4\n'
        'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 1,5\n'
        'Item 1.01: Serviço: auditoria; Unidade: hora; Quantidade: 2'
    )})
    chat = ContractConversation('', None, lambda value: value, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))

    def ask(question, context=None):
        return pilot.answer(document['id'], STAMP, question, followup=context)

    quantities = ask('Liste as quantidades previstas para os itens 1.01 e 1.1.')
    context = quantities['followup']
    assert context['items'] == ['1.01', '1.1'] and 'item' not in context
    question = 'Quais são as evidências de aceite desses dois itens?'
    accepted = ask(question, context)
    assert accepted['status'] == 'answered'
    assert [row['evidence']['A']['text'] for row in accepted['items']] == [
        'registro de calibração', 'laudo assinado.',
    ]
    assert accepted['followup'] == context
    assert ask('Qual é a evidência de aceite desse item?', context)['reason'] == 'which_item'
    assert ask(question.replace('dois', 'três'), context)['reason'] == 'which_items'
    duplicate = ask(question, {**context, 'items': ['1.01', '1.01']})
    assert duplicate['reason'] == 'which_items' and 'followup' not in duplicate
    measurement['content'] = measurement['content'].replace('registro de calibração', 'boletim assinado')
    expired = ask(question, context)
    assert expired['reason'] == 'which_items' and 'followup' not in expired
    renewed = ask('Quais as evidências de aceite dos itens 1.01 e 1.1?')
    assert renewed['items'][0]['evidence']['A']['text'] == 'boletim assinado'
    partial = ask('Quais as evidências de aceite dos itens 1 e 1.01?')
    assert partial['reason'] == 'some_items_require_review' and 'followup' not in partial
    assert [row['status'] for row in partial['items']] == ['review', 'answered']
    assert partial['answer'].endswith('Preciso confirmar a evidência de aceite do item 1.')
    assert chat.last_item is None and not chat.last_items and chat.parts == ({}, {}, [])


def test_binds_acceptance_from_a_complete_measurement_table(document):
    row = '| 1.1 | lote | conclusão | lista assinada | conferência pela fiscalização |'
    document['content']['sections'] = [
        {'number':'6.1','content':'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 8'},
        {'number':'11.2','content':'| Item | Unidade | Evento | Evidência | Aceite |\n| --- | --- | --- | --- | --- |\n'+row},
    ]
    (_, items, _), _ = bind(document)
    evidence = items['1.1']['acceptance']
    assert evidence.text == 'lista assinada, com conferência pela fiscalização'
    assert evidence.quote == row and evidence.ref == '11.2'


def test_draft_and_chat_use_the_approved_measurement_line_with_an_older_note(tmp_path, document):
    approved = '| 1.1 | lote | conclusão | ficha de inventário | vistoria assinada |'
    document['content']['sections'] = [
        {'number': '6', 'content': 'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 8'},
        {'number': '10', 'content': 'Aceite do item 1.1: recibo antigo da oficina.'},
        {'number': '11', 'content': '\n'.join((
            '| Item | Unidade | Evento | Evidência | Aceite |',
            '| --- | --- | --- | --- | --- |',
            approved,
        ))},
    ]
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    _, _, draft_sources = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP)
    (_, items, _), _ = bind(document)
    assert draft_sources['1.1']['acceptance']['quote'] == approved
    assert draft_sources['1.1']['acceptance']['text'] == 'ficha de inventário, com vistoria assinada'
    assert items['1.1']['acceptance'].quote == approved
    assert items['1.1']['acceptance'].text == draft_sources['1.1']['acceptance']['text']


def test_explicit_scope_uses_legacy_acceptance_only_from_measurement_section(tmp_path, document):
    document['content']['sections'] = [
        {'number': '5', 'content': 'Local de execução: Oficina fictícia.'},
        {'number': '6', 'content': ('Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 8\n'
                                    'Item 1.2: Serviço: inventário; Unidade: lote; Quantidade: 4')},
        {'number': '9', 'content': 'Prazo de execução: primeiro turno.'},
        {'number': '10', 'content': ('Aceite do item 1.1: recibo antigo da oficina.\n'
                                     'Aceite do item 1.2: ficha anterior.')},
        {'number': '11.2', 'content': 'Aceite do item 1.2: boletim de conferência atual.'},
    ]
    (_, items, _), _ = bind(document)
    assert 'acceptance' not in items['1.1']
    assert items['1.2']['acceptance'].text == 'boletim de conferência atual.'
    assert items['1.2']['acceptance'].ref == '11.2'
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    draft, _, evidence = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP)
    _, pending = clauses(draft)
    assert pending == {'1.1': ['measurement_evidence'], '1.2': []}
    assert evidence['1.2']['acceptance']['ref'] == '11.2'


def test_chat_keeps_confirmed_measurement_when_scope_quantity_is_pending(document):
    approved = '| 1.1 | lote | conclusão | ficha de inventário | vistoria assinada |'
    document['content']['sections'] = [
        {'number': '6', 'content': 'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade:'},
        {'number': '11', 'content': '\n'.join((
            '| Item | Unidade | Evento | Evidência | Aceite |',
            '| --- | --- | --- | --- | --- |',
            approved,
        ))},
    ]
    (_, items, _), _ = bind(document)
    assert 'quantity' not in items['1.1']
    assert items['1.1']['acceptance'].text == 'ficha de inventário, com vistoria assinada'
    assert items['1.1']['acceptance'].quote == approved


def test_pilot_names_pending_measurement_fields_without_replacing_an_accepted_item(document):
    class Writer:
        def generate(self, prompt, limit):
            return 'O aceite do item [I] exige [A].'

    document['content']['sections'] = [
        {'number': '6', 'content': '\n'.join((
            'Item 1.1: Serviço: ensaio; Unidade: lote; Quantidade: 8',
            'Item 1.2: Serviço: conferência; Unidade: lote; Quantidade:',
        ))},
        {'number': '11.3', 'content': '\n'.join((
            '| Item | Unidade | Evento | Evidência | Aceite |',
            '| --- | --- | --- | --- | --- |',
            '| 1.1 | lote | conclusão | ficha de inventário | vistoria assinada |',
            '| 1.2 | lote | conclusão | — | a confirmar |',
        ))},
    ]
    chat = ContractConversation('', None, lambda vector: vector, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_contract_route,
                                featurizer=lambda *_: torch.tensor([0., 0., 10., 0., 0.]))
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    answer = pilot.answer(document['id'], STAMP, 'Quais são as evidências de aceite dos itens 1.1 e 1.2?')
    first, second = answer['items']
    assert first['answer'] == 'O aceite do item 1.1 exige ficha de inventário, com vistoria assinada.'
    assert second['reason'] == 'evidence_missing'
    assert second['measurement_review'] == {
        'code': 'incomplete_measurement', 'pending_fields': ['evidence', 'acceptance'],
        'references': [{'source': SOURCE, 'ref': '11.3'}],
    }
    assert second['answer'] == 'Para o item 1.2, confirme a evidência de medição e a condição de aceite na seção 11.3 da ET.'
    assert answer['answer'] == f'{first["answer"]} {second["answer"]}'
    assert 'followup' not in answer
    quantity = pilot.answer(document['id'], STAMP, 'Qual é a quantidade prevista para o item 1.2?')
    assert quantity['reason'] == 'evidence_missing' and 'measurement_review' not in quantity


def test_pilot_explains_duplicate_measurement_criteria_only_for_acceptance_questions(document):
    document['content']['sections'] = [
        {'number': '6', 'content': 'Item 1.1: Serviço: ensaio; Unidade: lote; Quantidade: 8'},
        {'number': '11.1', 'content': 'Medição do item 1.1: Unidade: lote; Evento: conclusão; '
                                     'Evidência: ficha de inventário; Aceite: conferência assinada'},
        {'number': '11.2', 'content': 'Medição do item 1.1: Unidade: lote; Evento: conclusão; '
                                     'Evidência: recibo de transferência; Aceite: conferência assinada'},
    ]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []),
                                intent_resolver=explicit_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    answer = pilot.answer(document['id'], STAMP, 'Qual a evidência de aceite do item 1.1?')
    assert answer['reason'] == 'evidence_missing'
    assert answer['measurement_review'] == {
        'code': 'duplicate_measurement', 'criterion_count': 2,
        'references': [{'source': SOURCE, 'ref': '11.1'}, {'source': SOURCE, 'ref': '11.2'}],
    }
    assert answer['answer'] == ('Há 2 critérios de medição para o item 1.1 nas seções 11.1 e 11.2 da ET. '
                                'Confirme qual deles vale para o aceite.')
    executed = pilot.answer(document['id'], STAMP, 'O item 1.1 já foi recebido?')
    assert executed['reason'] == 'execution_evidence_required' and 'measurement_review' not in executed


def test_pilot_reads_an_acceptance_table_without_treating_it_as_an_execution_record(document):
    quote = '| 1.1 | termo de conferência | visto da fiscalização |'
    document['content']['sections'] = [
        {'number': '6', 'content': 'Item 1.1: Serviço: ensaio; Unidade: lote; Quantidade: 8'},
        {'number': '11.2', 'content': '\n'.join((
            '| **Item** | **Evidência** | **Aceite** |', '| --- | --- | --- |', quote,
        ))},
    ]

    class Writer:
        def generate(self, prompt, limit):
            return 'O aceite do item [I] exige [A].'

    chat = ContractConversation('', None, None, Writer(), evidence_parts=({}, {}, []),
                                intent_resolver=explicit_gps_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))

    def ask(question):
        return pilot.answer(document['id'], STAMP, question)

    question = 'Qual é a evidência de aceite do item 1.1?'
    approved = ask(question)
    assert approved['evidence']['A']['quote'] == quote and approved['evidence']['A']['ref'] == '11.2'
    assert 'termo de conferência' in approved['answer'] and 'visto da fiscalização' in approved['answer']
    executed = ask('O item 1.1 passou na vistoria?')
    assert executed['reason'] == 'execution_evidence_required' and 'evidence' not in executed
    assert ask('Qual é o critério de medição do item 1.1?')['reason'] == 'evidence_missing'
    document['content']['sections'][1]['content'] = document['content']['sections'][1]['content'].replace(
        'visto da fiscalização', 'a confirmar')
    pending = ask(question)
    assert pending['measurement_review']['pending_fields'] == ['acceptance'] and 'evidence' not in pending


@pytest.mark.parametrize('pending_evidence', [False, True])
def test_pilot_explains_conflicting_measurement_units_with_original_quotes(document, pending_evidence):
    scope = 'Item 1.1: Serviço: ensaio; Unidade: lote; Quantidade: 8'
    evidence = 'a confirmar' if pending_evidence else 'ficha de inventário'
    measurement = f'Medição do item 1.1: Unidade: hora; Evento: conclusão; Evidência: {evidence}; Aceite: assinatura'
    document['content']['sections'] = [{'number': '6.1', 'content': scope}, {'number': '11.2', 'content': measurement}]
    chat = ContractConversation('', None, None, None, evidence_parts=({}, {}, []), intent_resolver=explicit_contract_route)
    pilot = GpsPilot(chat, lambda _: (document, SOURCE))
    result = pilot.answer(document['id'], STAMP, 'Qual a evidência de aceite do item 1.1?')
    assert (result['status'], result['reason']) == ('review', 'evidence_missing')
    review = result['measurement_review']
    assert review['code'] == 'measurement_unit_conflict'
    assert review['pending_fields'] == (['evidence'] if pending_evidence else [])
    for role, text, quote, ref in (('scope', 'lotes', scope, '6.1'), ('criterion', 'hora', measurement, '11.2')):
        span = review['units'][role]
        assert (span['text'], span['quote'], span['source'], span['ref']) == (text, quote, SOURCE, ref)
    assert 'seção 6.1' in result['answer'] and 'seção 11.2' in result['answer']
    assert ('confirme a evidência de medição' in result['answer']) == pending_evidence
    assert 'evidence' not in result


def test_draft_ignores_fenced_examples_in_scope_and_acceptance(tmp_path, document):
    document['content']['sections'] = [
        {'number': '5', 'content': '```text\nLocal de execução: oficina de exemplo.\n```'},
        {'number': '6', 'content': 'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 8'},
        {'number': '9', 'content': 'Período de execução: primeiro turno.'},
        {'number': '11', 'content': '~~~\nAceite do item 1.1: recibo de exemplo.\n~~~'},
    ]
    path = tmp_path / 'et.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    draft, _, evidence = load_gps_draft(path, expected_id=document['id'], expected_updated_at=STAMP)
    assert 'location' not in draft['items'][0] and 'acceptance' not in draft['items'][0]
    assert evidence['1.1']['period']['text'] == 'primeiro turno'
    (_, items, _), _ = bind(document)
    assert 'acceptance' not in items['1.1']


@pytest.mark.parametrize('extra', ['pending', 'duplicate', 'wrong_unit', 'empty_marker'])
def test_requires_a_single_complete_linked_criterion_before_binding_table_acceptance(document, extra):
    row = '| 1.1 | lote | conclusão | lista assinada | conferência pela fiscalização |'
    columns = '| Item | Unidade | Evento | Evidência | Aceite |\n| --- | --- | --- | --- | --- |\n'
    if extra == 'pending':
        row = row.replace('conferência pela fiscalização','a confirmar')
    elif extra == 'duplicate':
        row += '\nMedição do item 1.1: Unidade: lote; Evento: conclusão; Evidência: vistoria; Aceite: confirmado'
    elif extra == 'empty_marker':
        row = row.replace('lista assinada','—')
    else:
        row = row.replace('| lote |','| hora |')
    document['content']['sections'] = [
        {'number':'6.1','content':'Item 1.1: Serviço: conferência; Unidade: lote; Quantidade: 8'},
        {'number':'11','content':columns+row},
    ]
    (_, items, _), _ = bind(document)
    assert 'acceptance' not in items['1.1']

from copy import deepcopy

import pytest

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_clause_draft import draft_gps_clause
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_parcel import extract_gps_parcel


STAMP = '2026-12-18T09:00:00'
ITEM = 'Item 6.2: Serviço: treinamento em Power BI; Unidade: TURMA; Quantidade: 6'


def approved(text=ITEM):
    return {'id': 'et-piloto', 'updated_at': STAMP, 'status': 'approved', 'document_type': 'ET',
            'content': {'collectedSections': [
                {'sectionId': 'activities', 'sectionNumber': '6', 'status': 'approved', 'content': text},
            ]}}


def selected(document):
    return {'expected_id': document['id'], 'expected_updated_at': document['updated_at'], 'source': 'et-piloto',
            'expected_document_sha256': gps_document_sha256(document)}


def test_extracts_a_single_parcel_from_the_approved_gps_section():
    document = approved(f'{ITEM}\nItem 6.3: Serviço: treinamento em SQL; Unidade: TURMA; Quantidade: 4')
    result = extract_gps_parcel(document, et_version=selected(document), item='6.2')
    assert result['status'] == 'verified' and result['medicao_propria']
    assert (result['atividade'], result['quantidade'], result['unidade']) == ('6.2', '6', 'turmas')
    assert result['evidencia'] == ITEM and result['secao'] == '6'
    assert result['fonte']['document_sha256'] == gps_document_sha256(document)


@pytest.mark.parametrize(('text', 'reason'), [
    (ITEM.replace('Quantidade: 6', 'Quantidade: '), 'quantity_unconfirmed'),
    (ITEM.replace('Quantidade: 6', 'Quantidade: 6.000'), 'quantity_unconfirmed'),
    (ITEM.replace('Unidade: TURMA', 'Unidade: a definir'), 'unit_unconfirmed'),
    ('| Item | Serviço | Unidade | Quantidade | Preço |\n'
     '|---|---|---|---|---|\n| 6.2 | treinamento em Power BI | TURMA | 6 | a cotar |', 'scope_has_financial_text'),
    (ITEM + '\nItem 6.3: Serviço: treinamento; Unidade: TURMA; Quantidade: 3\n'
     'O treinamento em Power BI está incorporado ao item 6.3.', 'incorporated_activity'),
])
def test_returns_review_when_the_parcel_cannot_be_certified(text, reason):
    document = approved(text)
    result = extract_gps_parcel(document, et_version=selected(document), item='6.2')
    assert result['status'] == 'review' and result['medicao_propria'] is None
    assert reason in result['pendencias']
    if reason == 'quantity_unconfirmed':
        assert result['quantidade'] is None
    if reason == 'scope_has_financial_text':
        assert result['evidencia'] is None


def test_rejects_stale_hash_draft_and_duplicate_item():
    document = approved()
    new = deepcopy(document)
    new['content']['collectedSections'][0]['content'] = ITEM.replace('Quantidade: 6', 'Quantidade: 5')
    with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
        extract_gps_parcel(new, et_version=selected(document), item='6.2')
    draft = {**document, 'status': 'draft'}
    with pytest.raises(DocumentReview, match='gps_document_unapproved'):
        extract_gps_parcel(draft, et_version=selected(draft), item='6.2')
    duplicate = approved(f'{ITEM}\n{ITEM}')
    with pytest.raises(DocumentReview, match='gps_pair_conflicting_et_scope'):
        extract_gps_parcel(duplicate, et_version=selected(duplicate), item='6.2')


def test_clause_binds_approved_item_and_ignores_competing_sources():
    exclusion = 'Exclusão do item 6.2: locação de computadores'
    approved_acceptance = 'Aceite do item 6.2: lista de presença assinada'
    document = approved(f'{ITEM}\n{exclusion}\nFora do escopo do item 6.3: horas de consultoria')
    document['content']['collectedSections'].extend([
        {'number': '11', 'status': 'complete', 'content': approved_acceptance},
        {'number': '11.2', 'status': 'draft', 'content': 'Aceite do item 6.2: recibo verbal'},
    ])
    result = draft_gps_clause(document, et_version=selected(document), item='6.2')
    assert result['status'] == 'draft'
    assert result['clausula'] == ('A contratada deve executar 6 turmas. O escopo exclui locação de computadores. '
                                  'O aceite exige lista de presença assinada.')
    assert result['evidencias']['Q']['quote'] == ITEM
    assert result['evidencias']['S']['quote'] == exclusion
    assert result['evidencias']['A']['quote'] in approved_acceptance
    assert result['fonte']['document_sha256'] == gps_document_sha256(document)


@pytest.mark.parametrize(('exclusions', 'acceptance', 'pending'), [
    ('', 'protocolo aprovado', 'exclusion_unconfirmed'),
    ('Exclusão do item 6.2: a definir', 'protocolo aprovado', 'exclusion_unconfirmed'),
    ('Exclusão do item 6.2: transporte\nExclusão do item 6.2: montagem', 'protocolo aprovado', 'exclusion_conflict'),
    ('Exclusão do item 6.2: transporte', 'pendente', 'acceptance_unconfirmed'),
    ('Exclusão do item 6.2: transporte por R$ 100,00', 'protocolo aprovado', 'scope_has_financial_text'),
])
def test_clause_returns_a_review_without_inventing_fields(exclusions, acceptance, pending):
    document = approved(f'{ITEM}\n{exclusions}')
    document['content']['collectedSections'].append({'number': '11', 'content': f'Aceite do item 6.2: {acceptance}'})
    result = draft_gps_clause(document, et_version=selected(document), item='6.2')
    assert result['status'] == 'review' and 'clausula' not in result
    assert pending in result['pendencias']


def test_clause_uses_localized_unit_for_canonical_measurement_check():
    document = approved(f'{ITEM}\nExclusão do item 6.2: viagens')
    sections = document['content']['collectedSections']
    rule = 'Medição do item 6.2: Unidade: {unit}; Evento: conclusão; Evidência: lista; Aceite: assinatura'
    sections.append({'number': '11', 'content': rule.format(unit='TURMA')})
    assert draft_gps_clause(document, et_version=selected(document), item='6.2')['status'] == 'draft'
    sections[1]['content'] = rule.format(unit='HORA')
    review = draft_gps_clause(document, et_version=selected(document), item='6.2')
    assert review['pendencias'] == ['acceptance_unconfirmed']

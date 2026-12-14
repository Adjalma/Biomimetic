import pytest

from kuma_native.document_qa import answer_question


DOCUMENT = (
    'Objeto: Revisão de projetores\n'
    'Local: Sala Jatobá\nPrazo: 27 dias\nLimite: Sem compra de equipamentos\n'
    'Aceite do item 17: ficha de vistoria assinada\n'
    'Item 17: Serviço: Conferência óptica; Unidade: lote; Quantidade: 34\n'
)


@pytest.mark.parametrize('question,expected', [
    ('Qual é o objeto do contrato?', 'Revisão de projetores'),
    ('Onde o serviço será executado?', 'Sala Jatobá'),
    ('Qual é o prazo?', '27 dias'),
    ('O que fica fora do escopo?', 'Sem compra de equipamentos'),
    ('Qual é o serviço do item 17?', 'Conferência óptica'),
    ('Qual é a unidade de medida do item 17?', 'lote'),
    ('Qual é a quantidade do item 17?', '34'),
    ('Qual é o critério de aceitação do item 17?', 'ficha de vistoria assinada'),
])
def test_answer_cites_original_byte_range(question, expected):
    result = answer_question(DOCUMENT, question)
    assert result['status'] == 'answered'
    span = result['evidence']
    assert DOCUMENT.encode()[span['start']:span['end']].decode() == result['answer'] == expected


@pytest.mark.parametrize('document,question,reason', [
    (DOCUMENT, 'Quanto custa o item 17?', 'unsupported_question'),
    (DOCUMENT, 'Qual é a unidade do item 18?', 'item_not_found'),
    (DOCUMENT.replace('Prazo:', 'Local: Outro endereço\nPrazo:'), 'Qual é o local de execução?', 'conflict:location'),
])
def test_review_instead_of_unsupported_answer(document, question, reason):
    assert answer_question(document, question) == {'status': 'review', 'reason': reason}

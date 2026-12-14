import pytest

from kuma_native.document_evidence import DocumentReview, extract_document


HEADER = 'Objeto: Revisão\nLocal: São Bento\n  Piso térreo\nPrazo: 9 dias\nLimite: Sem obra\n'
ITEMS = (
    'Item 9: Serviço: Conferência; Unidade: peça; Quantidade: 2\n'
    'Item 2:\nServiço: Registro\nUnidade: lote\nQuantidade: 12,5\n'
)
ACCEPTANCE = 'Aceite do item 2: laudo\nAceite do item 9: ficha\n'


def test_link_items_to_acceptance_with_utf8_document_provenance():
    document = HEADER + ACCEPTANCE + ITEMS
    header, rows, _ = extract_document(document)
    assert list(rows) == [2, 9]
    assert (rows[2]['service'].text, rows[2]['acceptance'].text) == ('Registro', 'laudo')
    assert (rows[9]['service'].text, rows[9]['acceptance'].text) == ('Conferência', 'ficha')
    assert header['location'].text == 'São Bento\n  Piso térreo'
    for evidence in (*header.values(), *(field for row in rows.values() for field in row.values())):
        assert document.encode()[evidence.start:evidence.end].decode() == evidence.text


@pytest.mark.parametrize('document,reason', [
    (HEADER + ITEMS + ACCEPTANCE.replace('item 9', 'item 99'), 'orphan_acceptance'),
    (HEADER + ITEMS + ACCEPTANCE + 'Aceite do item 9: laudo\n', 'conflict:9'),
    (HEADER + ITEMS.replace('Quantidade: 12,5\n', '') + ACCEPTANCE, 'missing:quantity'),
])
def test_ambiguous_documents_request_review(document, reason):
    with pytest.raises(DocumentReview, match=reason):
        extract_document(document)

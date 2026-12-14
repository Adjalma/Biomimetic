import pytest

from kuma_native.document_evidence import DocumentReview
from kuma_native.public_procurement import corroborate_items, pdf_delivery_fields, pncp_items


def test_pdf_delivery_scope_separates_warranty_and_delivery():
    source = (
        '5.2. Os bens deverão ser entregues no seguinte endereço: Unidade Sul\n'
        '  Bloco 2\n\n5.3. Garantia pelo prazo de 12 meses.\f'
        '11.2. Do Prazo de execução e vigência: A entrega do bem deverá ocorrer no prazo máximo de '
        '30 (trinta) dias, após o\n recebimento da Nota de Empenho.\n'
    )
    fields = pdf_delivery_fields(source, 'source.pdf')
    assert fields['location'].text == 'Unidade Sul Bloco 2'
    assert fields['deadline'].text == '30 (trinta) dias, após o recebimento da Nota de Empenho'
    assert fields['deadline'].page == 2 and fields['deadline'].ref == '11.2'


def test_api_and_pdf_keep_quantity_separate_from_price():
    items = pncp_items([{'numeroItem': 7, 'quantidade': 4.0, 'unidadeMedida': 'Unidade'}], 'api')
    text = '  7   Amostra retangular              Unidade       3.249,0000       4,00 ________________ _______________'
    cited = corroborate_items(items, text, 'tabela.pdf')
    assert cited[7].text == '4' and cited[7].quote == '4,00'
    assert items[7]['unit'].text == 'unidades'
    with pytest.raises(DocumentReview, match='pdf_api_quantity_conflict'):
        corroborate_items(items, text.replace('4,00 ___', '5,00 ___'), 'tabela.pdf')


def test_conflicting_pdf_addresses_are_not_accepted():
    source = (
        '5.2. Os bens deverão ser entregues no seguinte endereço: Unidade Sul\n\n'
        '5.3. Os bens deverão ser entregues no seguinte endereço: Unidade Norte\n'
    )
    assert 'location' not in pdf_delivery_fields(source, 'tabela.pdf')

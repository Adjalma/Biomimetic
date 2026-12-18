import pytest

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_ppu_preview import preview_gps_ppu


def et(scope, measurement):
    return {'id': 'et-teste', 'updated_at': '2026-12-18T09:00:00', 'status': 'approved', 'document_type': 'ET',
            'content': {'sections': [{'number': '6', 'content': scope}, {'number': '11', 'content': measurement}]}}


def preview(document, digest=None):
    return preview_gps_ppu(document, et_version={
        'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
        'expected_document_sha256': digest or gps_document_sha256(document), 'source': document['id'],
    })


ITEM = 'Item 6.1: Serviço: vistoria de juntas; Unidade: UN; Quantidade: 3'
CRITERION = 'Medição do item 6.1: Unidade: UN; Evento: conclusão; Evidência: laudo; Aceite: validação técnica'


def test_preview_links_decimal_quantity_and_criterion_and_skips_incorporated_item():
    doc = et(ITEM + '\nItem 6.2: Serviço: verificação auxiliar; Unidade: UN; Quantidade: 1\n'
             'A verificação auxiliar está incorporada ao item 6.1.', CRITERION)
    result = preview(doc)
    parent, child = result['rows']
    assert result['status'] == 'verified' and not result['findings']
    assert parent['quantity'] == '3' and parent['unit'] == 'unidades'
    assert parent['scope_quote'] == ITEM and parent['measurement']['acceptance']['quote'] == CRITERION
    assert child['status'] == 'incorporated' and child['quantity'] is None and child['measurement'] is None
    assert child['incorporated_into']['item'] == '6.1'
    decimal_scope = ITEM.replace('UN; Quantidade: 3', 'm2; Quantidade: 3,5')
    decimal_measurement = CRITERION.replace('Unidade: UN', 'Unidade: m²')
    decimal, = preview(et(decimal_scope, decimal_measurement))['rows']
    assert (decimal['quantity'], decimal['unit']) == ('3,5', 'm²')


@pytest.mark.parametrize(('criterion', 'reason'), [
    ('', 'missing_measurement'),
    (CRITERION.replace('Unidade: UN', 'Unidade: HORA'), 'measurement_unit_conflict'),
    (CRITERION.replace('Evidência: laudo', 'Evidência: a confirmar'), 'incomplete_measurement'),
    (CRITERION + '\n' + CRITERION.replace('validação técnica', 'protocolo escrito'), 'duplicate_measurement'),
    (CRITERION.replace('Evidência: laudo', 'Evidência: recibo de R$ 100,00'), 'scope_has_financial_text'),
])
def test_preview_marks_unverified_measurement(criterion, reason):
    result = preview(et(ITEM, criterion))
    row, = result['rows']
    assert result['status'] == 'review' and row['status'] == 'review'
    assert row['pending'] == [reason] and row['measurement'] is None


def test_preview_flags_unanchored_criterion_and_rejects_stale_snapshot():
    document = et(ITEM, CRITERION + '\n' + CRITERION.replace('6.1', '6.99'))
    result = preview(document)
    assert result['status'] == 'review'
    assert [finding['item'] for finding in result['findings']] == ['6.99']
    with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
        preview(document, 'b'*64)

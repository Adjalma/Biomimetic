from kuma_native.joint_review import ppu_review


def test_quantity_review_preserves_valid_wrapped_evidence():
    rows = [('Quantitativo: 10,5\n; Identificador: 2', ['2', '', '', '10,5'])]
    assert ppu_review(iter(rows)) is None
    assert ppu_review([(rows[0][0], ['2', '', '', '11'])]) == 'prediction_mismatch'


def test_quantity_review_detects_missing_and_conflicting_source():
    prediction = ['2', '', '', '10']
    assert ppu_review([('Item: 2; Serviço: Exemplo', prediction)]) == 'quantity_missing_or_invalid'
    assert ppu_review([
        ('Item: 2; Quantidade: 10', prediction),
        ('Item: 2; Quantidade: 11', prediction),
    ]) == 'quantity_conflict'


def test_location_review_distinguishes_reference_and_conflict():
    from kuma_native.joint_review import location_review

    assert location_review('Local de referência: Sede; Local: Anexo\nSala A', 'Anexo\nSala A') is None
    assert location_review('Local de referência: Sede', 'Sede') == 'location_missing'
    assert location_review('Local: Sede; Local de execução: Anexo', 'Anexo') == 'location_conflict'
    assert location_review('Local: Sede', 'Anexo') == 'location_prediction_mismatch'

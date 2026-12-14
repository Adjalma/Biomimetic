from kuma_native.joint_location import location_candidates, select_location


def test_complete_span_returns_utf8_evidence_with_newline():
    source = 'Objeto: Revisão; Local: São Bento\nPiso térreo ; Local de referência: Sede'
    first, second = location_candidates(source)
    assert source.encode()[first.start:first.end].decode() == 'São Bento\nPiso térreo'
    start, end = [0] * len(source.encode()), [0] * len(source.encode())
    start[first.start] = end[first.end - 1] = 2
    assert select_location(source, start, end) == (first, None)
    start[second.start] = end[second.end - 1] = 4
    assert select_location(source, start, end) == (second, 'location_prediction_mismatch')


def test_review_for_missing_or_conflicting_local():
    assert select_location('Objeto: Revisão', [], []) == (None, 'location_missing')
    source = 'Local: Anexo; Local de execução: Pátio'
    scores = [0] * len(source.encode())
    assert select_location(source, scores, scores)[1] == 'location_conflict'

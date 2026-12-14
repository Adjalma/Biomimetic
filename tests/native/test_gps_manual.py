from hashlib import sha256

from kuma_native.gps_manual import GpsManual


def test_procedural_answers_preserve_the_curated_note_and_request_clarification(tmp_path):
    evidence='Conferência da turma exige lista de presença para a medição.'
    path=tmp_path/'medicao.md'
    path.write_text(f'# Medição da turma\n\n{evidence}\n',encoding='utf-8')
    manual=GpsManual(tmp_path)
    reply=manual.answer('Qual comprovação de medição da turma?')
    assert reply['status']=='answered' and reply['answer']==evidence
    assert reply['evidence']['reference']=='medicao.md'
    assert reply['evidence']['passage_sha256']==sha256(evidence.encode()).hexdigest()
    assert manual.answer('Como trocar um filtro doméstico?')['reason']=='procedure_evidence_uncertain'
    assert manual.answer('Qual a quantidade do item 1.1 neste contrato?')['reason']=='gps_document_required'
    for question in ('O item nº 2.04 já foi recebido?', 'A fiscalização assinou o laudo de medição da turma?',
                     'Qual a quantidade prevista na ET selecionada?', 'Qual é a quantidade prevista na PPU?'):
        result = manual.answer(question)
        assert result['reason'] == 'gps_document_required' and 'evidence' not in result
    assert manual.answer('Se a fiscalização mediu a turma, como registrar a medição?')['status'] == 'answered'
    (tmp_path/'outra.md').write_text(path.read_text(encoding='utf-8'),encoding='utf-8')
    assert GpsManual(tmp_path).answer('Qual comprovação de medição da turma?')['status']=='review'

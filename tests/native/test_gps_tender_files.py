import hashlib
import json

import pytest

from kuma_native import gps_tender_files
from kuma_native.document_evidence import DocumentReview


def test_tender_revision_binds_pdf_bytes_and_json_values(monkeypatch):
    tender = 'contratação de teste'
    edital = b'%PDF-1.7 edital'
    revision = b'%PDF-1.7 errata'
    items = [{'numeroItem': 1, 'quantidade': 2}]
    canonical = json.dumps(items, sort_keys=True, separators=(',', ':')).encode()

    def digest(data):
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(gps_tender_files, 'TENDER_FILES', {tender: ('calibração', 'teste', {
        'edital': (digest(edital), 'arquivos/1'), 'revisao': (digest(revision), 'arquivos/2'),
        'itens': (digest(canonical), 'itens'),
    })})
    monkeypatch.setattr(gps_tender_files, 'extract_pdf_text', lambda data: data.decode())
    result = gps_tender_files.read_tender_files([revision, b'[ { "quantidade": 2, "numeroItem": 1 } ]', edital])
    assert result['contract'] == tender and result['records'] == items
    assert result['documents']['revisao']['text'] == revision.decode()

    for invalid in ([revision, b'[{"numeroItem":1,"quantidade":3}]', edital],
                    [revision, canonical, edital + b' alterado'], [edital, canonical]):
        with pytest.raises(DocumentReview, match='tender_file_revision_unconfirmed'):
            gps_tender_files.read_tender_files(invalid)

"""Check reading both sources without crossing the configured scope."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace

import pytest

from kuma_native.research_sources import load_sources, lookup


@pytest.fixture
def gps():
    calls = []
    documents = {
        '/api/v1/procedures/context': {'context': (
            '### PROCEDIMENTO: Recebimento\nCategoria: et_creation\n'
            'Exigir laudo assinado para medição.\n---\n'
            '### PROCEDIMENTO: Prévia\nCategoria: ppu_creation\n'
            'CONTEÚDO INTEGRAL NÃO VERIFICADO. Prévia apenas:\nLaudo incompleto.\n---\n'
        )},
        '/api/v1/documents/id-1': {
            'id': 'id-1', 'document_type': 'ET', 'status': 'approved',
            'updated_at': '2026-12-12T12:00:00Z', 'title': 'Documento fictício',
            'content': {
                'sections': [{'number': '6', 'content': 'Laudo de vistoria e registro de aceite.'}],
                'ppuItems': [{'itemNumber': '04', 'description': 'Laudo de aceite', 'unit': 'lote',
                              'quantity': 8, 'unitPrice': 9999}],
            },
        },
    }

    class Server(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.command, self.path, self.headers.get('Authorization')))
            if self.path == '/api/v1/documents/redirecionar':
                self.send_response(302)
                self.send_header('Location', '/api/v1/documents/id-1')
                self.end_headers()
                return
            if self.path not in documents:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(documents[self.path]).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Server)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', calls
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_lookup_cites_obsidian_and_gps(tmp_path, gps, monkeypatch):
    vault = tmp_path / 'ET-PPU'
    vault.mkdir()
    note = vault / 'medicao.md'
    note.write_text('---\nstatus: revisado\n---\n# Medição\n\nLaudo e evidência técnica.\n', encoding='utf-8')
    outside = tmp_path / 'outro.md'
    outside.write_text('Laudo em arquivo fora do escopo.', encoding='utf-8')
    (vault / 'atalho.md').symlink_to(outside)
    (vault / '.oculta.md').write_text('Laudo oculto.', encoding='utf-8')
    original = note.read_bytes()
    url, calls = gps
    monkeypatch.setenv('KUMA_GPS_TOKEN', 'token-ficticio')
    args = SimpleNamespace(obsidian_root=vault, gps_url=url, gps_document_id=['id-1'], gps_export=[])
    passages, errors = load_sources(args)
    result = lookup('Que laudo exige a medição?', passages, errors, 8)
    assert result['source_errors'] == []
    assert {row['source'] for row in result['sources']} == {'obsidian', 'gps_procedure', 'gps_document'}
    assert all('9999' not in row['text'] and 'incompleto' not in row['text'] for row in result['sources'])
    cited, = [row for row in result['sources'] if row['source'] == 'obsidian']
    assert cited['reference'] == 'medicao.md'
    assert cited['line'] == 6
    assert note.read_bytes() == original
    assert [row[:2] for row in calls] == [('GET', '/api/v1/procedures/context'),
                                        ('GET', '/api/v1/documents/id-1')]
    assert all(auth == 'Bearer token-ficticio' for _, _, auth in calls)


def test_gps_does_not_follow_redirects(gps, monkeypatch):
    url, calls = gps
    monkeypatch.setenv('KUMA_GPS_TOKEN', 'token-ficticio')
    args = SimpleNamespace(obsidian_root=None, gps_url=url, gps_document_id=['redirecionar'], gps_export=[])
    passages, errors = load_sources(args)
    assert any(p.source == 'gps_procedure' for p in passages)
    assert errors == [{'source': 'gps', 'detail': 'GPS respondeu com HTTP 302'}]
    assert len(calls) == 2


def test_conversation_validates_remote_snapshot_before_answering(gps, monkeypatch, tmp_path):
    url, calls = gps
    monkeypatch.setenv('KUMA_GPS_TOKEN', 'token-ficticio')
    absent = str(tmp_path/'unused.pt')
    completed = subprocess.run(
        [sys.executable, '-m', 'tools.kuma_contract_chat', '-', absent, absent, absent,
         '--gps-url', url, '--gps-revision', 'id-1', '2026-12-11T12:00:00Z',
         'Qual a quantidade do item 4?'],
        check=True, capture_output=True, text=True,
    )
    answer, = json.loads(completed.stdout)
    assert answer['reason'] == 'gps_snapshot_mismatch'
    assert calls == [('GET', '/api/v1/documents/id-1', 'Bearer token-ficticio')]

"""Exercise the packaged GPS CLI against a local read-only fictional API."""

from argparse import ArgumentParser
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(profile, installer, audit, output, *, research=None):
    active, archived = map(read, (profile, audit))
    if (not archived['complete'] or not archived['fictional'] or archived['promoted']
            or active['checkpoint_sha256'] != archived['checkpoint_sha256']):
        raise ValueError('Expected the verified fictional ET and PPU for this installer')
    et, ppu = deepcopy(archived['exports']['et']), deepcopy(archived['exports']['swapped_ppu'])
    et.update(document_type='especificacao_tecnica', document_number='ET-FICTICIA-13', title='ET fictícia de inventário')
    ppu.update(document_type='planilha_precos', document_number='PPU-FICTICIA-13', title='PPU fictícia de inventário')
    # Bind the PPU to the export as returned by the local test API.
    ppu['content']['sourceETRevision']['document_sha256'] = gps_document_sha256(et)
    records = {doc['id']: doc for doc in (et, ppu)}
    token = 'sessao-ficticia-do-instalador'
    requests = []

    class Api(BaseHTTPRequestHandler):
        def do_GET(self):
            authorized = self.headers.get('Authorization') == f'Bearer {token}'
            requests.append({'method': 'GET', 'path': self.path, 'authorized': authorized})
            suffix = self.path.removeprefix('/api/v1/documents/')
            if not authorized or not self.path.startswith('/api/v1/documents/'):
                self.send_error(403)
                return
            if not suffix:
                entry = list(records.values())
            else:
                entry = records.get(suffix)
            if entry is None:
                self.send_error(404)
                return
            content = json.dumps(entry, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_args):
            pass

    bundle = installer if research is None else research
    with TemporaryDirectory(prefix='kuma-installer-pair-') as directory, ZipFile(bundle) as archive:
        root = Path(directory)
        portable = json.loads(archive.read('perfil-kuma-local.json'))
        if portable['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('The installer profile differs from the active release')
        checkpoint = portable['local_path']
        for member in archive.namelist():
            if member != checkpoint:
                archive.extract(member, root)
        (root / checkpoint).symlink_to(Path(active['local_path']))
        with ThreadingHTTPServer(('127.0.0.1', 0), Api) as api:
            server = Thread(target=api.serve_forever, daemon=True)
            server.start()
            try:
                command = [sys.executable, 'consultar-gps-local.py', '--gps-url', f'http://127.0.0.1:{api.server_port}']
                lookup = subprocess.run(command, cwd=root, text=True, capture_output=True, check=True, timeout=180,
                                        input=f'{token}\n\n1\nQual é a quantidade na ET para o item 2.04?\nO serviço terminou?\n\n')
                pair = subprocess.run([*command, '--comparar-quantidade'], cwd=root, text=True, capture_output=True,
                                      check=True, timeout=60, input=f'{token}\n{et["id"]}\n{ppu["id"]}\n2.40,2.04,2.4\n')
            finally:
                api.shutdown()
                server.join()
    checks = {'listed_et_and_ppu': all(doc['document_number'] in lookup.stdout for doc in (et, ppu)),
              'et_with_citation': '4 lote' in lookup.stdout and 'Seção ou item 6' in lookup.stdout,
              'pair_two_differences': pair.stdout.count('Os quantitativos divergem.') == 2,
              'pair_one_match': pair.stdout.count('Os quantitativos coincidem.') == 1,
              'pair_six_citations': sum(line.startswith(('ET · ', 'PPU · ')) for line in pair.stdout.splitlines()) == 6,
              'authorized_reads': bool(requests) and all(row['method'] == 'GET' and row['authorized'] for row in requests),
              'token_absent_from_output': token not in (lookup.stdout + pair.stdout)}
    if research is not None:
        checks['explicit_execution_record_requested'] = 'preciso do registro de execução correspondente' in lookup.stdout
    report = {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'installer_sha256': file_hash(installer),
                          'fixture_sha256': file_hash(audit), 'checks': checks, 'requests': requests,
                          'lookup': lookup.stdout, 'pair': pair.stdout}
    if research is not None:
        report['research_package'] = True
    write_report(output, report)
    print(checks, flush=True)
    if not all(checks.values()):
        print(lookup.stdout, pair.stdout, flush=True)
        raise ValueError('The packaged ET and PPU comparison differed from the expected output')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'installer', 'audit', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--research', type=Path)
    run(**vars(parser.parse_args()))

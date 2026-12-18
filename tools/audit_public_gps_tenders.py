"""Audit the two published tender packages through the local Kuma API."""
from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile


BASELINE = Path(__file__).resolve().parents[1] / 'docs/kuma/piloto-v3/extracao-gps/calibracao-drenagem-editais-pncp.json'
INPUTS = {
    'calibração': ({'edital': ('cal-8.pdf', 'Edital final com Anexo I'), 'revisao': ('cal-7.pdf', 'Errata 01')},
                  'cal-itens.json'),
    'drenagem': ({'edital': ('pd-1.pdf', 'Edital republicado'), 'tecnico': ('pd-2.pdf', 'Termo de referência'),
                  'revisao': ('pd-5.zip', 'Esclarecimento 01/2026')}, 'pd-itens.json'),
}


def extract(source, digest):
    data = source.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'A revisão do arquivo mudou: {source.name}')
    if source.suffix == '.zip':
        with ZipFile(source) as archive:
            members = [info for info in archive.infolist() if info.filename.casefold().endswith('_resposta.pdf')]
            if len(members) != 1 or members[0].file_size > 20_000_000:
                raise ValueError(f'Resposta oficial ausente ou ambígua em {source.name}')
            data = archive.read(members[0])
    result = run(['pdftotext', '-layout', '-', '-'], input=data, capture_output=True, check=True, timeout=20)
    return result.stdout.decode()


def audit(api, payload):
    request = Request(f'{api.rstrip("/")}/gps/demand/public-tender',
                      json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=90) as response:
        return json.load(response)


def check_rejected(api, payload, code):
    try:
        audit(api, payload)
    except HTTPError as error:
        if error.code == 422 and json.load(error)['error']['code'].startswith(code):
            return True
        raise
    raise ValueError(f'A revisão inválida foi aceita: {code}')


def check_case(api, root, case):
    started = perf_counter()
    family = case['family']
    inputs, items_name = INPUTS[family]
    sources = {row['kind']: row for row in case['published_documents']}
    documents = {}
    for role, (filename, kind) in inputs.items():
        source = sources[kind]
        documents[role] = {'source': source['url'], 'text': extract(root / filename, source['sha256'])}
    items_file = (root / items_name).read_bytes()
    item_metadata = case['published_items']
    if sha256(items_file).hexdigest() != item_metadata['sha256_of_retrieved_file']:
        raise ValueError(f'A revisão dos itens mudou: {items_name}')
    payload = {'family': family, 'contract': case['pncp'], 'documents': documents,
               'records': json.loads(items_file), 'items_source': item_metadata['url']}
    extracted = perf_counter()
    result = audit(api, payload)
    elapsed = perf_counter() - started
    parts = result['et']['content']['sections']
    rows = result['ppu']['document']['content']['ppu_items']
    assert len(parts) == 13 and all(part['content'] for part in parts)
    assert len(rows) == case['rows']
    assert sum(Decimal(str(row['quantity'])) for row in rows) == Decimal(case['quantity_total'])
    official = payload['records'][:case['rows']]
    assert [(Decimal(str(row['quantity'])), row['unit'].casefold()) for row in rows] == [
        (Decimal(str(record['quantidade'])), 'un' if family == 'calibração' else record['unidadeMedida'].casefold())
        for record in official]
    for section in parts:
        if section['number'] == '6':
            continue
        for passage in result['evidence'][section['number']]['passages']:
            text = next(doc['text'] for doc in documents.values() if doc['source'] == passage['source'])
            assert ' '.join(passage['quote'].split()) in ' '.join(text.split())
    opinions = []
    for item in result['opinions']:
        quote = item['evidence']['quote']
        criteria = item['criteria']
        opinions.append({'id': item['id'], 'status': item['status'],
                         'literal_explanation': quote in (item.get('explanation') or ''),
                         'resolved': sum(bool(row.get('rule')) and row['result'] != 'pending' for row in criteria),
                         'criteria': len(criteria), 'pending': item['pending'],
                         'findings': [row['title'] for row in criteria if row['result'] == 'finding']})
    assert len(opinions) == 5
    assert all(item['literal_explanation'] for item in opinions)
    absent = {role: doc for role, doc in documents.items() if role != 'revisao'}
    controls = {'missing_revision': check_rejected(api, payload | {'documents': absent}, 'tender_attachments')}
    changed = [payload['records'][0] | {'quantidade': 2}, *payload['records'][1:]]
    controls['official_quantity_changed'] = check_rejected(
        api, payload | {'records': changed},
        'item_pdf_pncp_conflict' if family == 'calibração' else 'global_service_quantity_unconfirmed')
    return {'family': family, 'pncp': case['pncp'], 'pdf_extraction_ms': round((extracted - started) * 1000, 2),
            'total_ms': round(elapsed * 1000, 2), 'timing_ms': result['timing_ms'],
            'sections': len(parts), 'rows': len(rows), 'quantity_total': case['quantity_total'],
            'opinions': opinions, 'controls': controls,
            'source_revision': result['source_revision']}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--api', default='http://127.0.0.1:11435/v1')
    args = parser.parse_args()
    baseline = json.loads(BASELINE.read_text())
    results = []
    for case in baseline['reports']:
        report = check_case(args.api, args.directory, case)
        results.append(report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()

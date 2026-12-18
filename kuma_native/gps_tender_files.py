"""Extract the pinned public tender files without writing uploaded paths to disk."""
from hashlib import sha256
from io import BytesIO
import json
from subprocess import CalledProcessError, TimeoutExpired, run
from zipfile import BadZipFile, ZipFile

from .document_evidence import DocumentReview


MAX_TENDER_FILE_BYTES = 10_000_000

# Role and authority come from the published revisions verified in the PNCP
# retest. PDFs and ZIPs match byte for byte. JSON formatting can vary.
TENDER_FILES = {
    '80257355000108-1-000498/2026': (
        'calibração', '80257355000108/compras/2026/498', {
            'edital': ('7bf63a4af1c49769b53e1ddd5c85efbde4b90dd8bd5ffa5b847424213a6f4c9b', 'arquivos/8'),
            'revisao': ('347a3e9fac5462bc40ad22b05d6af35d083755b1114a17a5cea6dbdb715a61a5', 'arquivos/7'),
            'itens': ('e12b91a2ca5eefbaf17b210c1625253e37a95e1ab40faa8b5b3b466a981444aa',
                      'itens?pagina=1&tamanhoPagina=50'),
        }),
    '46638714000120-1-000387/2026': (
        'drenagem', '46638714000120/compras/2026/387', {
            'edital': ('b2f21bdf69ba2aa770c13ba4b2cb6a1d804f8ab5000e1c5fa22c32ffd1a63245', 'arquivos/1'),
            'tecnico': ('bf5d9ad89692e26189293750d41ccdb3621984b645af631fb0830bc08e0e4faa', 'arquivos/2'),
            'revisao': ('f077df084aff8411bc646e6440167c5df1161e086cb7ebd61c1307b0890d0848', 'arquivos/5'),
            'itens': ('3ec9e185747d7eb2ee31083776a1dfca44a7900f705af5b8ef439824e3dadae3', 'itens'),
        }),
}


def extract_pdf_text(data):
    if data.startswith(b'PK'):
        try:
            with ZipFile(BytesIO(data)) as archive:
                members = [info for info in archive.infolist()
                           if info.filename.casefold().endswith('_resposta.pdf')]
                if len(members) != 1 or members[0].file_size > MAX_TENDER_FILE_BYTES:
                    raise DocumentReview('tender_archive_unconfirmed')
                data = archive.read(members[0])
        except (BadZipFile, RuntimeError, NotImplementedError) as error:
            raise DocumentReview('tender_archive_unreadable') from error
    if not data.startswith(b'%PDF-'):
        raise DocumentReview('tender_not_pdf')
    try:
        result = run(['pdftotext', '-layout', '-', '-'], input=data, capture_output=True, check=True, timeout=20)
        text = result.stdout.decode()
    except FileNotFoundError as error:
        raise DocumentReview('tender_pdf_extractor_unavailable') from error
    except (CalledProcessError, TimeoutExpired, UnicodeDecodeError) as error:
        raise DocumentReview('tender_pdf_unreadable') from error
    if not text.strip() or len(text) > 2_000_000:
        raise DocumentReview('tender_pdf_text_unusable')
    return text


def read_tender_files(files):
    by_hash = {}
    for data in files:
        if not data.startswith((b'%PDF-', b'PK')):
            try:
                records = json.loads(data)
                data = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
            except (ValueError, RecursionError) as error:
                raise DocumentReview('tender_items_unreadable') from error
        by_hash[sha256(data).hexdigest()] = data
    for contract, (family, location, revisions) in TENDER_FILES.items():
        if set(by_hash) != {digest for digest, _ in revisions.values()} or len(files) != len(revisions):
            continue
        documents = {}
        for role, (digest, endpoint) in revisions.items():
            if role != 'itens':
                documents[role] = {'source': f'https://pncp.gov.br/pncp-api/v1/orgaos/{location}/{endpoint}',
                                   'text': extract_pdf_text(by_hash[digest])}
        digest, endpoint = revisions['itens']
        return {'family': family, 'contract': contract, 'documents': documents,
                'records': json.loads(by_hash[digest]),
                'items_source': f'https://pncp.gov.br/api/pncp/v1/orgaos/{location}/{endpoint}'}
    raise DocumentReview('tender_file_revision_unconfirmed')

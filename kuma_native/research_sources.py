"""Read-only evidence lookup across a selected Obsidian folder and GPS."""
import argparse
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


_MAX_NOTE = 2 * 1024 * 1024
_MAX_JSON = 20 * 1024 * 1024
_PROCEDURE_HEADER = re.compile(r'^### PROCEDIMENTO: (.+)\nCategoria: (.+)\n', re.M)
_QUERY_WORDS = frozenset('a ao as com como da das de do dos e em na nas no nos o os para por qual quais que uma'.split())


@dataclass(frozen=True)
class Passage:
    source: str
    title: str
    reference: str
    line: int
    text: str


def _passages(source, title, reference, text, first_line=1):
    """Keep line citations to original text, splitting long paragraphs at line boundaries."""
    lines = text.splitlines()
    start = 0
    size = 0
    for i, line in enumerate(lines):
        if len(line) > 950:
            if size:
                yield Passage(source, title, reference, first_line + start, '\n'.join(lines[start:i]))
            for offset in range(0, len(line), 950):
                yield Passage(source, title, reference, first_line + i, line[offset:offset + 950])
            start, size = i + 1, 0
            continue
        if not line.strip() or (size and size + len(line) > 950):
            if size:
                yield Passage(source, title, reference, first_line + start, '\n'.join(lines[start:i]))
            start, size = i, 0
            if not line.strip():
                start = i + 1
                continue
        size += len(line) + 1
    if size:
        yield Passage(source, title, reference, first_line + start, '\n'.join(lines[start:]))


def obsidian_passages(root):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('A pasta técnica do Obsidian precisa ser um diretório')
    for directory, dirs, names in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(name for name in dirs if not name.startswith('.') and not (base/name).is_symlink())
        for name in sorted(names):
            path = base/name
            if name.startswith('.') or path.suffix.lower() != '.md' or path.is_symlink() or not path.is_file():
                continue
            if not path.resolve().is_relative_to(root):
                continue
            try:
                with path.open('rb') as stream:
                    raw = stream.read(_MAX_NOTE + 1)
                if len(raw) > _MAX_NOTE:
                    continue
                text = raw.decode('utf-8-sig')
            except (OSError, UnicodeError):
                continue
            # Metadata is outside the citable body.
            header = re.match(r'\A---\r?\n.*?\r?\n---\s*(?:\r?\n|\Z)', text, re.S)
            offset = header.end() if header else 0
            body = text[offset:]
            heading = re.search(r'^#\s+(.+)$', body, re.M)
            if heading and not body[:heading.start()].strip():
                offset += heading.end()
                body = text[offset:]
            yield from _passages('obsidian', heading[1].strip() if heading else path.stem,
                                 path.relative_to(root).as_posix(), body, text.count('\n', 0, offset) + 1)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _gps_root(url):
    parsed = urlsplit(url.strip())
    local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.scheme not in ('http', 'https') or (parsed.scheme == 'http' and not local)):
        raise ValueError('Use a URL HTTPS do GPS ou HTTP no endereço local de desenvolvimento')
    root = url.strip().rstrip('/')
    return root if root.endswith('/api/v1') else root + '/api/v1'


def _fetch_json(url, token):
    request = Request(url, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'},
                      method='GET')
    with build_opener(_NoRedirect()).open(request, timeout=15) as response:
        raw = response.read(_MAX_JSON + 1)
    if len(raw) > _MAX_JSON:
        raise ValueError('A resposta do GPS excedeu o limite. Consulte um documento específico')
    return json.loads(raw, parse_float=Decimal)


def procedure_passages(payload, reference):
    context = payload.get('context', '') if isinstance(payload, dict) else ''
    if not isinstance(context, str):
        raise ValueError('Contexto de procedimentos inválido')
    headers = list(_PROCEDURE_HEADER.finditer(context))
    for i, header in enumerate(headers):
        stop = headers[i + 1].start() if i + 1 < len(headers) else len(context)
        body = re.sub(r'\r?\n---\s*\Z', '', context[header.end():stop])
        if body.lstrip().startswith('CONTEÚDO INTEGRAL NÃO VERIFICADO'):
            continue
        line = context.count('\n', 0, header.end()) + 1
        yield from _passages('gps_procedure', f'{header[1]} ({header[2]})', reference, body, line)


def _rows(payload, *names):
    for name in names:
        rows = payload.get(name)
        if isinstance(rows, dict):
            rows = list(rows.values())
        if isinstance(rows, list) and rows:
            return (row for row in rows if isinstance(row, dict))
    return ()


def document_passages(payload, reference):
    if not isinstance(payload, dict):
        raise ValueError('Documento do GPS inválido')
    payload = payload.get('document', payload)
    if not isinstance(payload, dict):
        raise ValueError('Documento do GPS inválido')
    content = payload.get('content', payload)
    if not isinstance(content, dict):
        return
    title = str(payload.get('title') or content.get('title') or 'Documento GPS')
    for position, row in enumerate(_rows(content, 'sections', 'collectedSections', 'collected_sections'), 1):
        text = row.get('content')
        if isinstance(text, str):
            label = str(row.get('number') or row.get('id') or position)
            yield from _passages('gps_document', title, reference + '#secao-' + quote(label, safe=''), text)
    for position, row in enumerate(_rows(content, 'ppuItems', 'ppu_items', 'collectedPPUItems', 'collected_ppu_items'), 1):
        label = str(row.get('itemNumber') or row.get('item_number') or position)
        fields = (('Item', label), ('Descrição', row.get('description')), ('Unidade', row.get('unit')),
                  ('Quantidade', row.get('quantity')), ('Evidência ET', row.get('sourceSection6Excerpt')))
        text = '\n'.join(f'{name}: {value}' for name, value in fields
                         if isinstance(value, (str, int, float, Decimal)) and str(value).strip())
        yield from _passages('gps_document', title, reference + '#item-' + quote(label, safe=''), text)


def _require_gps_token(token):
    if not token or any(char in token for char in '\r\n'):
        raise ValueError('Configure KUMA_GPS_TOKEN com uma sessão autorizada do GPS')


def fetch_gps_document(url, token, identifier, *, fetch=_fetch_json):
    """Read only the identified document and return the same source used by the API."""
    _require_gps_token(token)
    if not identifier or identifier in ('.', '..'):
        raise ValueError('Informe o identificador do documento selecionado no GPS')
    reference = _gps_root(url) + '/documents/' + quote(identifier, safe='')
    return fetch(reference, token), reference


def gps_passages(url, token, document_ids=(), *, fetch=_fetch_json):
    _require_gps_token(token)
    root = _gps_root(url)
    procedure_url = root + '/procedures/context'
    yield from procedure_passages(fetch(procedure_url, token), procedure_url)
    documents_url = root + '/documents/'
    if document_ids:
        for identifier in document_ids:
            url = documents_url + quote(identifier, safe='')
            yield from document_passages(fetch(url, token), url)
    else:
        records = fetch(documents_url, token)
        if not isinstance(records, list):
            raise ValueError('Lista de documentos do GPS inválida')
        for record in records:
            if isinstance(record, dict):
                url = documents_url + quote(str(record.get('id', '')), safe='')
                yield from document_passages(record, url)


def _words(text):
    normalized = unicodedata.normalize('NFD', text.casefold())
    plain = ''.join(char for char in normalized if not unicodedata.combining(char))
    return set(re.findall(r'[a-z0-9]+', plain)) - _QUERY_WORDS


def ranked_passages(question, passages):
    """Rank passages with the same lexical evidence weights across research tools."""
    query = _words(question)
    if not query:
        return []
    matches = []
    for passage in passages:
        evidence = query & _words(passage.text)
        if evidence:
            weight = 2 * len(evidence) + len(query & _words(passage.title))
            matches.append((weight, passage))
    matches.sort(key=lambda item: (-item[0], item[1].source, item[1].reference, item[1].line))
    return matches


def search(question, passages, limit=5):
    if not 1 <= limit <= 30:
        raise ValueError('O limite de trechos deve ficar entre 1 e 30')
    return [asdict(passage) for _, passage in ranked_passages(question,passages)[:limit]]


def add_source_options(parser):
    parser.add_argument('--obsidian-root', type=Path, help='Pasta técnica dentro do cofre Obsidian')
    parser.add_argument('--gps-url', help='URL do GPS. A sessão vem de KUMA_GPS_TOKEN')
    parser.add_argument('--gps-document-id', action='append', default=[], help='Restringe os documentos do GPS')
    parser.add_argument('--gps-export', type=Path, action='append', default=[], help='Documento exportado pelo GPS')
    parser.add_argument('--source-limit', type=int, default=5, help='Máximo de trechos por consulta')


def load_sources(args):
    passages, errors = [], []
    if args.obsidian_root:
        try:
            passages.extend(obsidian_passages(args.obsidian_root))
        except (OSError, ValueError) as error:
            errors.append({'source': 'obsidian', 'detail': str(error)})
    if args.gps_url:
        try:
            passages.extend(gps_passages(args.gps_url, os.environ.get('KUMA_GPS_TOKEN'), args.gps_document_id))
        except HTTPError as error:
            errors.append({'source': 'gps', 'detail': f'GPS respondeu com HTTP {error.code}'})
        except (OSError, URLError, ValueError) as error:
            errors.append({'source': 'gps', 'detail': str(error)})
    for path in args.gps_export:
        try:
            with path.open('rb') as stream:
                raw = stream.read(_MAX_JSON + 1)
            if len(raw) > _MAX_JSON:
                raise ValueError('A exportação excede o limite de leitura')
            passages.extend(document_passages(json.loads(raw), str(path)))
        except (OSError, ValueError) as error:
            errors.append({'source': 'gps_export', 'detail': str(error)})
    return passages, errors


def lookup(question, passages, errors, limit):
    found = search(question, passages, limit)
    return {'status': 'found' if found else 'review', 'sources': found, 'source_errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('question')
    add_source_options(parser)
    args = parser.parse_args()
    if not (args.obsidian_root or args.gps_url or args.gps_export):
        parser.error('Indique pelo menos uma fonte.')
    if args.gps_document_id and not args.gps_url:
        parser.error('--gps-document-id exige --gps-url.')
    if not 1 <= args.source_limit <= 30:
        parser.error('--source-limit deve ficar entre 1 e 30.')
    passages, errors = load_sources(args)
    print(json.dumps(lookup(args.question, passages, errors, args.source_limit), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

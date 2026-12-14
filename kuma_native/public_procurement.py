"""Read public PNCP item records and narrow, explicit PDF delivery clauses."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

from .document_evidence import DocumentReview


@dataclass(frozen=True)
class SourceEvidence:
    text: str
    quote: str
    source: str
    ref: str
    page: int | None = None


_EACH_DELIVERY = re.compile(
    r'(?im)^\s*(?P<ref>\d+(?:\.\d+)+)\.\s+'
    r'(?:Os bens|Os produtos|Os materiais) deverão ser entregues no seguinte endereço\s*:\s*'
    r'(?P<text>[^\n]+(?:\n[ \t]+\S[^\n]*)*)'
)
_ORDER_DEADLINE = re.compile(
    r'(?im)^\s*(?P<ref>\d+(?:\.\d+)+)\.\s+'
    r'(?:Do Prazo de execução e vigência\s*:\s*)?'
    r'A entrega (?:do|dos) [^\n]{1,100}? deverá ocorrer no prazo máximo de\s+'
    r'(?P<text>\d+(?:\s*\([^()\n]+\))?\s+dias(?:\s+úteis|\s+corridos)?'
    r'\s*,?\s+após o\s+recebimento da Nota de Empenho)\.',
)
_TABLE_ITEM = re.compile(
    r'^\s{0,5}(?P<num>[1-9]\d*)\s{2,}.*?\s{2,}(?P<unit>Unidade|UN|UND|Lote)\s{2,}'
    r'(?P<price>[\d.]+,\d+)\s{2,}(?P<qty>[\d.]+,\d+)\s+_{3,}\s+_{3,}\s*$',
    re.I,
)


def _number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise DocumentReview('invalid_public_quantity') from error
    if not number.is_finite() or number <= 0:
        raise DocumentReview('invalid_public_quantity')
    return format(number.normalize(), 'f').replace('.', ',')


def pncp_items(records, url):
    items = {}
    for record in records:
        identifier = record['numeroItem']
        if type(identifier) is not int or identifier < 1 or identifier in items:
            raise DocumentReview('public_item_ambiguous')
        qty = _number(record['quantidade'])
        raw_unit = record['unidadeMedida']
        unit = raw_unit.strip()
        if not unit:
            raise DocumentReview('public_unit_missing')
        if unit.casefold() in ('unidade', 'un', 'und', 'unidades'):
            unit = 'unidade' if qty == '1' else 'unidades'
        if unit.casefold() in ('lote', 'lotes'):
            unit = 'lote' if qty == '1' else 'lotes'
        items[identifier] = {
            'quantity': SourceEvidence(qty, str(record['quantidade']), url, f'Item {identifier} / quantidade'),
            'unit': SourceEvidence(unit, raw_unit, url, f'Item {identifier} / unidadeMedida'),
        }
    return items


def pdf_delivery_fields(text, url):
    """Resolve only unambiguous delivery facts with an explicit clause and PDF page."""
    fields = {}
    for key, pattern in (('location', _EACH_DELIVERY), ('deadline', _ORDER_DEADLINE)):
        matches = [SourceEvidence(' '.join(m['text'].split()), m['text'], url, m['ref'], number)
                   for number, page in enumerate(text.split('\f'), 1)
                   for m in pattern.finditer(page)]
        values = {m.text for m in matches}
        if len(values) == 1:
            fields[key] = matches[0]
    return fields


def corroborate_items(items, pdf_text, url):
    """Add PDF confirmation for tabular item quantities; fail closed on conflicts."""
    matched = {}
    for number, page in enumerate(pdf_text.split('\f'), 1):
        for line in page.splitlines():
            match = _TABLE_ITEM.fullmatch(line)
            if not match:
                continue
            identifier = int(match['num'])
            if identifier not in items:
                continue
            raw_quantity = match['qty']
            quantity = _number(raw_quantity.replace('.', '').replace(',', '.'))
            evidence = SourceEvidence(quantity, raw_quantity, url, f'Item {identifier} / coluna Quantidade', number)
            if quantity != items[identifier]['quantity'].text or identifier in matched:
                raise DocumentReview('pdf_api_quantity_conflict')
            matched[identifier] = evidence
    return matched


def load_public_case(directory, name, urls, *, clause_documents=None):
    directory = Path(directory)
    records = json.loads((directory / f'{name}-items.json').read_text())
    items = pncp_items(records, urls['items'])
    txt = directory / f'{name}-0.txt'
    header = pdf_delivery_fields(txt.read_text(), urls['document']) if txt.exists() else {}
    if clause_documents is not None:
        from .contract_clauses import extract_clause_fields

        sources = [(txt.read_text(), urls['document'])] if txt.exists() else []
        sources.extend((Path(document).read_text(), url) for document, url in clause_documents)
        header.update(extract_clause_fields(sources))
    table = directory / f'{name}-1.txt'
    if table.exists() and urls.get('table'):
        for item, span in corroborate_items(items, table.read_text(), urls['table']).items():
            items[item]['quantity_pdf'] = span
    return header, items, []


def pncp_references(cnpj, year, seq, attachment):
    prefix = f'https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{year}/{seq}'
    download = f'https://pncp.gov.br/pncp-api/v1/orgaos/{cnpj}/compras/{year}/{seq}/arquivos/{attachment}'
    return {'portal': f'https://pncp.gov.br/app/editais/{cnpj}/{year}/{seq}',
            'items': prefix + '/itens', 'document': download, 'table': download}

"""Extract auditable evidence from experimental ET/PPU plain-text documents."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Evidence:
    text: str
    start: int
    end: int
    line: int


class DocumentReview(ValueError):
    """The supported document grammar could not resolve a unique fact."""


_LABEL = re.compile(r"^\s*([^:]+?)\s*:\s*(.*)$")
_ITEM = re.compile(r"item\s+([1-9]\d*)", re.I)
_ACCEPT = re.compile(r"aceite (?:do )?item\s+([1-9]\d*)", re.I)
_HEADERS = {
    'objeto': 'object', 'local': 'location', 'local de execução': 'location',
    'unidade de execução': 'location', 'prazo': 'deadline', 'limite': 'limits',
    'local de referência': 'reference', 'endereço administrativo': 'reference',
}
_FIELDS = {'serviço': 'service', 'unidade': 'unit', 'quantidade': 'quantity', 'aceite': 'acceptance'}


def _segments(source):
    # Indented continuation lines belong to the preceding labeled field.
    pattern = r"(?m)(?:^|(?<=;))[ \t]*([^;\r\n]*?\S)[ \t]*:[ \t]*([^;\r\n]*(?:\r?\n[ \t]+[^:;\r\n]+)*)"
    for match in re.finditer(pattern, source):
        label, field = match.groups()
        value = field.strip()
        start = match.start(2) + len(field) - len(field.lstrip())
        end = start + len(value)
        yield label.strip().casefold(), Evidence(
            value, len(source[:start].encode()), len(source[:end].encode()),
            source.count('\n', 0, start) + 1,
        )


def _put(fields, key, evidence):
    if key in fields and fields[key].text != evidence.text:
        raise DocumentReview(f'conflict:{key}')
    fields.setdefault(key, evidence)


def extract_document(source):
    """Return contract evidence indexed by item ID, with half-open byte ranges."""
    header, items, acceptances, references = {}, {}, {}, []
    current = None
    for label, evidence in _segments(source):
        item = _ITEM.fullmatch(label)
        acceptance = _ACCEPT.fullmatch(label)
        if item:
            current = int(item[1])
            if current in items:
                raise DocumentReview('duplicate_item')
            items[current] = {}
            if evidence.text:
                prefix = _LABEL.fullmatch(evidence.text)
                if prefix is None or prefix[1].casefold() != 'serviço':
                    raise DocumentReview('unsupported_item_header')
                value = prefix[2].strip()
                start = evidence.start + len(evidence.text[:prefix.start(2)].encode())
                items[current]['service'] = Evidence(value, start, start + len(value.encode()), evidence.line)
        elif acceptance:
            _put(acceptances, int(acceptance[1]), evidence)
            current = None
        elif label in _HEADERS:
            key = _HEADERS[label]
            if key == 'reference':
                references.append(evidence)
            else:
                _put(header, key, evidence)
            current = None
        elif label in _FIELDS:
            if current is None:
                raise DocumentReview('orphan_item_field')
            _put(items[current], _FIELDS[label], evidence)
        else:
            current = None
    if not items:
        raise DocumentReview('no_items')
    for identifier, evidence in acceptances.items():
        if identifier not in items:
            raise DocumentReview('orphan_acceptance')
        _put(items[identifier], 'acceptance', evidence)
    for key in ('object', 'location', 'deadline', 'limits'):
        if key not in header or not header[key].text:
            raise DocumentReview(f'missing:{key}')
    for row in items.values():
        for key in ('service', 'unit', 'quantity', 'acceptance'):
            if key not in row or not row[key].text:
                raise DocumentReview(f'missing:{key}')
        if not re.fullmatch(r'\d+(?:[.,]\d+)?', row['quantity'].text):
            raise DocumentReview('invalid_quantity')
    return header, dict(sorted(items.items())), references

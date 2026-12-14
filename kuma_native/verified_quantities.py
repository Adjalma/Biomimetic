"""Compare technical quantities while retaining the documented number format."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re


_MACHINE = re.compile(r'[0-9]+(?:\.[0-9]+)?\Z')
_PORTUGUESE = re.compile(r'(?:[0-9]+|[1-9][0-9]{0,2}(?:\.[0-9]{3})+)(?:,[0-9]+)?\Z')
_FORMATS = ('machine', 'pt-BR', 'unknown')
_UNIT_FORMS = (
    ('unidade', 'unidades'), ('lote', 'lotes'), ('peça', 'peças'), ('caixa', 'caixas'),
    ('kit', 'kits'), ('conjunto', 'conjuntos'), ('hora', 'horas'), ('dia', 'dias'),
    ('turma', 'turmas'), ('relatório', 'relatórios'), ('evento', 'eventos'), ('serviço', 'serviços'),
    ('módulo', 'módulos'),
)


@dataclass(frozen=True)
class Quantity:
    raw: object
    value: Decimal | None
    status: str


def read_quantity(raw, number_format='unknown'):
    if number_format not in _FORMATS:
        raise ValueError('Unsupported quantity format')
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return Quantity(raw, None, 'missing')
    if isinstance(raw, (Decimal, int, float)) and not isinstance(raw, bool):
        try:
            value = Decimal(str(raw))
        except InvalidOperation:
            return Quantity(raw, None, 'invalid')
        return (Quantity(raw, value, 'verified') if value.is_finite() and value >= 0
                else Quantity(raw, None, 'invalid'))
    if not isinstance(raw, str):
        return Quantity(raw, None, 'invalid')

    token = raw.strip()
    matches = set()
    if number_format in ('machine', 'unknown') and _MACHINE.fullmatch(token):
        matches.add(Decimal(token))
    if number_format in ('pt-BR', 'unknown') and _PORTUGUESE.fullmatch(token):
        matches.add(Decimal(token.replace('.', '').replace(',', '.')))
    if len(matches) > 1:
        return Quantity(raw, None, 'ambiguous_format')
    if not matches:
        return Quantity(raw, None, 'invalid')
    return Quantity(raw, matches.pop(), 'verified')


def compare_quantities(et, ppu, *, et_format='unknown', ppu_format='unknown'):
    """Distinguish confirmed disagreement from missing or ambiguous evidence."""
    left = read_quantity(et, et_format)
    right = read_quantity(ppu, ppu_format)
    if left.value is None:
        status = 'source_unconfirmed'
    elif right.value is None:
        status = 'proposal_unconfirmed'
    else:
        status = 'equal' if left.value == right.value else 'different'
    return status, left, right


def quantity_label(value, unit):
    """Format a verified number and inflect common Portuguese measurement nouns."""
    lower = unit.casefold()
    for forms in _UNIT_FORMS:
        if lower in forms:
            unit = forms[0] if value == 1 else forms[1]
            break
    return f"{format(value, 'f').replace('.', ',')} {unit}"

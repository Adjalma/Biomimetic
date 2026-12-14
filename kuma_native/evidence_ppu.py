"""Experimental, conservative evidence extractor for explicitly labelled PPU rows.

Not a neural model, not a general contract parser, and not connected to GPS.
Rejects ambiguous or incomplete rows instead of supplying missing facts.
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class EvidenceRow:
    identifier: int
    service: str
    unit: str
    quantity: str
    source_line: int


class UnsupportedEvidence(ValueError):
    pass


_ITEM = re.compile(r"^\s*Item\s+(\d+)\s*:\s*serviço\s+([^;]+);\s*unidade\s+([^;]+);\s*quantidade\s+([^;]+);\s*aceite:\s*([^;]+)\s*$", re.I)
_QUANTITY = re.compile(r"(?:\d+(?:[.,]\d+)?|não informada)", re.I)


def extract_rows(source: str) -> tuple[EvidenceRow, ...]:
    rows = {}
    for line_number, line in enumerate(source.splitlines(), 1):
        if not re.match(r"^\s*Item\b", line, re.I):
            continue
        match = _ITEM.fullmatch(line)
        if not match:
            raise UnsupportedEvidence(f"Item não interpretável na linha {line_number}")
        identifier = int(match[1])
        service, unit, quantity = (match[i].strip() for i in (2, 3, 4))
        if identifier < 1 or identifier in rows or not service or not unit or not _QUANTITY.fullmatch(quantity):
            raise UnsupportedEvidence(f"Dados ambíguos na linha {line_number}")
        if any("|" in value for value in (service, unit, quantity)):
            raise UnsupportedEvidence("Separador incompatível com tabela")
        rows[identifier] = EvidenceRow(identifier, service, unit, quantity, line_number)
    if not rows:
        raise UnsupportedEvidence("Nenhum item explícito encontrado")
    return tuple(rows[key] for key in sorted(rows))


def render_ppu(rows: tuple[EvidenceRow, ...]) -> str:
    return "Item | Serviço | Unidade | Quantidade\n" + "\n".join(
        f"{row.identifier} | {row.service} | {row.unit} | {row.quantity}" for row in rows
    )


def verify_ppu(source: str, generated: str) -> bool:
    """Fail closed unless the candidate matches the supported evidence exactly.

    This accepts only the canonical price-free table, not arbitrary prose.
    """
    try:
        expected = render_ppu(extract_rows(source))
    except UnsupportedEvidence:
        return False
    return generated.strip() == expected

"""Select complete source spans for the experimental ET location field."""
import re
from dataclasses import dataclass

from .joint_review import location_review


_FIELD = re.compile(
    r"(?:^|;)\s*(?:local(?: de execução| de referência| de entrega)?"
    r"|unidade de execução|endereço administrativo)\s*:\s*([^;]+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LocationCandidate:
    text: str
    start: int
    end: int


def location_candidates(source):
    """Return candidates with UTF-8 byte offsets (end exclusive)."""
    result = []
    for match in _FIELD.finditer(source):
        field = match[1]
        value = field.strip()
        if value:
            start = match.start(1) + len(field) - len(field.lstrip())
            offset = len(source[:start].encode())
            result.append(LocationCandidate(value, offset, offset + len(value.encode())))
    return result


def select_location(source, start_scores, end_scores):
    """Rank complete spans and release the top choice only if evidence agrees."""
    candidates = location_candidates(source)
    if not candidates:
        return None, 'location_missing'
    selected = max(candidates, key=lambda c: float(start_scores[c.start] + end_scores[c.end - 1]))
    return selected, location_review(source, selected.text)

def rank_document_location(backbone, head, header, references):
    """Rank the automatically located header candidates in document order."""
    import torch
    from .evidence_learning import features

    fields = [
        ('Local de execução', header['location']),
        *(('Local de referência', reference) for reference in references),
        ('Objeto', header['object']), ('Prazo', header['deadline']), ('Limite', header['limits']),
    ]
    fields.sort(key=lambda pair: pair[1].start)
    source = ' ; '.join(f'{label}: {span.text}' for label, span in fields)
    with torch.inference_mode():
        embedding = features(backbone, source).unsqueeze(0)
        device = next(head.parameters()).device
        scores = head(embedding.to(device), torch.tensor([1], device=device),
                      torch.tensor([embedding.shape[1]]))[0, 2:4]
        selected, review = select_location(source, *scores)
    return selected, review

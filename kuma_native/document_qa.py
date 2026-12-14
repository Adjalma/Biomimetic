"""Answer supported ET/PPU questions with exact excerpts from a plain-text source."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import unicodedata

from .document_evidence import DocumentReview, extract_document


_HEADER_QUESTIONS = {
    'object': r'qual (?:e )?o objeto(?: do contrato)?',
    'location': r'onde (?:sera executado o servico|o servico sera executado)|qual (?:e )?o local de execucao',
    'deadline': r'qual (?:e )?o prazo(?: (?:de execucao|do contrato))?',
    'limits': r'qual (?:e )?o limite(?: do escopo)?|o que fica fora do escopo',
}
_ITEM_QUESTIONS = {
    'service': r'qual (?:e )?o servico',
    'unit': r'qual (?:e )?a unidade(?: de medida)?',
    'quantity': r'qual (?:e )?a quantidade',
    'acceptance': r'qual (?:e )?o (?:aceite|criterio de aceitacao)|como (?:e|sera) aceito o item',
}


def _normalize(question):
    chars = unicodedata.normalize('NFD', question.casefold())
    return ' '.join(''.join(char for char in chars if not unicodedata.combining(char)).split()).removesuffix('?').strip()


def _target(question):
    query = _normalize(question)
    for field, pattern in _HEADER_QUESTIONS.items():
        if re.fullmatch(pattern, query):
            return field, None
    for field, pattern in _ITEM_QUESTIONS.items():
        match = re.fullmatch(rf'(?:{pattern}) (?:d[oe] item )?([1-9][0-9]*)', query)
        if match:
            return field, int(match[1])
    return None


def answer_question(source, question):
    """Return one literal answer and provenance, or a specific review reason."""
    target = _target(question)
    if target is None:
        return {'status': 'review', 'reason': 'unsupported_question'}
    field, item = target
    try:
        header, rows, _ = extract_document(source)
    except DocumentReview as error:
        return {'status': 'review', 'reason': str(error)}
    if item is not None and item not in rows:
        return {'status': 'review', 'reason': 'item_not_found'}
    evidence = header[field] if item is None else rows[item][field]
    return {'status': 'answered', 'answer': evidence.text, 'evidence': asdict(evidence)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('document', type=Path)
    parser.add_argument('question')
    args = parser.parse_args()
    with args.document.open(encoding='utf-8', newline='') as stream:
        result = answer_question(stream.read(), args.question)
    print(json.dumps(result, ensure_ascii=False, indent=2))

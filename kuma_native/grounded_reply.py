"""Bind a generated Portuguese reply to the supplied evidence values."""
import re


_MARKER = re.compile(r'\[([A-Z])\]')
_NO_EVIDENCE_REPLIES = {
    'o documento não informa isso.',
    'a fonte não informa isso.',
    'essa informação não consta no trecho fornecido.',
}


def render_reply(raw, values):
    """Reject missing/extra references before inserting verbatim evidence."""
    raw = raw.strip()
    if not values:
        return raw if raw.casefold() in _NO_EVIDENCE_REPLIES else None
    markers = _MARKER.findall(raw)
    remaining = _MARKER.sub('', raw)
    if (sorted(markers) != sorted(values) or re.search(r'[\[\]\d�]', remaining)
            or not raw.endswith(('.', '!', '?')) or '\n' in raw):
        return None
    return _MARKER.sub(lambda match: values[match[1]], raw)


def exact_reply_prefix(choices):
    """Detect when additional bytes can no longer match a complete accepted reply."""
    accepted = {choice.strip().casefold() for choice in choices}

    def can_complete(raw):
        prefix = raw.lstrip().casefold()
        return prefix.rstrip() in accepted or any(choice.startswith(prefix) for choice in accepted)

    return can_complete


FIELDS = {
    'L': 'Local de execução', 'D': 'Prazo', 'I': 'Item',
    'A': 'Comprovante de aceite', 'Q': 'Quantidade e unidade', 'S': 'Fora do escopo',
    'P': 'Prazo e condição de pagamento', 'V': 'Vigência da contratação',
    'G': 'Garantia do objeto', 'R': 'Recebimento definitivo', 'T': 'Recebimento provisório',
}

def reply_prompt(question, keys):
    fields = '\n'.join(f'{FIELDS[key]}: [{key}]' for key in keys) or 'Sem evidência relevante.'
    return f'Kuma, responda em português usando as referências.\nFonte:\n{fields}\nPergunta: {question}\nResposta:'

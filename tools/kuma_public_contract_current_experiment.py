"""Guard current end dates and explicit published item quantities."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_topics_experiment import answer_public_topics


END_DATE = re.compile(r'\b(?:até que (?:dia|data)|qual (?:a|é a) data (?:final|de término)|quando (?:vence|termina))\b', re.I)
CURRENT = re.compile(r'\b(?:vigência atual|contrato vigente|vigência em vigor|hoje|em vigor agora)\b', re.I)
PLANNED = re.compile(r'\b(?:consta|constam|previst[oa]s?|publicad[oa]s?|portal|cadastro|licit[aã]\w*)\b', re.I)
QUANTITY = re.compile(r'\b(?:quantidade|quantitativo|quantas?\s+(?:unidades|caixas|peças|lotes))\b', re.I)
ITEM = re.compile(r'\bitem\s+(\d{1,9})\b(?!\.\d)', re.I)
MORE_ITEMS = re.compile(r'\bitens\b|\bitem\s+\d+\s*(?:e|ou|,)\s*\d', re.I)
OTHER_TOPIC = re.compile(r'\b(?:pagamento|preço|valor|custo|entreg\w*|mediç\w*|medid\w*|aceite)\b', re.I)


def answer_current_or_quantity(chat, question):
    if CURRENT.search(question) and END_DATE.search(question):
        return review_response('execution_evidence_required')
    first = answer_public_topics(chat, question)
    item_ids = set(ITEM.findall(question))
    if (first['status'] != 'answered' and first.get('reason') != 'execution_evidence_required'
            and len(item_ids) == 1 and PLANNED.search(question) and QUANTITY.search(question)
            and not MORE_ITEMS.search(question) and not OTHER_TOPIC.search(question)):
        item, = item_ids
        return chat.answer(f'Qual é o quantitativo publicado para o item {item}?')
    return first

"""Handle an explicit commercial follow-up using a contract's verified item selection."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_current_experiment import ITEM, MORE_ITEMS, QUANTITY
from tools.kuma_public_contract_partial_experiment import PRICE, answer_partial_public_item


FOLLOWUP = re.compile(r'^(?:e\s+)?(?:o\s+)?(?:preço|valor unitário|valor total|custo)(?:\s+(?:desse|deste|do) item)?[?!.]?$', re.I)


def answer_public_price_followup(chat, question):
    text = ' '.join(question.split())
    if not PRICE.search(text) or QUANTITY.search(text):
        return answer_partial_public_item(chat, question)
    items = set(ITEM.findall(text))
    if len(items) > 1 or MORE_ITEMS.search(text):
        return review_response('which_item')
    if items:
        item, = map(int, items)
        chat.last_item, chat.last_items = None, ()
        if item not in chat.parts[1]:
            return review_response('item_not_found')
        chat.last_item = item
    elif FOLLOWUP.fullmatch(text):
        if chat.last_item is None or chat.last_items:
            return review_response('which_item')
        item = chat.last_item
        if item not in chat.parts[1]:
            return review_response('item_not_found')
    else:
        return answer_partial_public_item(chat, question)
    return {'status': 'review', 'reason': 'commercial_evidence_required', 'item': item,
            'answer': f'Para confirmar o preço do item {item}, preciso da fonte comercial correspondente.'}

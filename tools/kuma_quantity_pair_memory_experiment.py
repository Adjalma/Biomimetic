"""Carry a pair of cited published items through a public contract conversation."""

import re

from kuma_native.contract_conversation import review_response
from tools.kuma_public_contract_current_experiment import ITEM
from tools.kuma_public_quantity_comparison_experiment import PAIR


PAIR_REFERENCE = re.compile(r'\b(?:(?:d?esses|d?estes|os)\s+dois\s+itens|ambos os itens)\b', re.I)
QUANTITY_REQUEST = re.compile(r'\b(?:quantidade|quantitativo|unidades|diferença)\b', re.I)
EXECUTED = re.compile(r'\b(?:efetivamente|executad[oa]s?|entregaram|recebid[oa]s?)\b', re.I)
QUANTITY_REF = re.compile(r'Item (\d+) / quantidade')


class QuantityPairMemory:
    """Keep a pair for this conversation only, based on cited item records."""

    def __init__(self, respond):
        self.respond = respond
        self.pair = ()

    def __call__(self, chat, question):
        implicit = PAIR_REFERENCE.search(question)
        if implicit and not ITEM.search(question) and not PAIR.search(question) and QUANTITY_REQUEST.search(question):
            if EXECUTED.search(question):
                return review_response('execution_evidence_required')
            if not self.pair:
                return review_response('which_items')
            first, second = self.pair
            question = PAIR_REFERENCE.sub(f'os itens {first} e {second}', question)
            question = f"{question.rstrip('?.!')} conforme o portal?"
        reply = self.respond(chat, question)
        quantities = tuple(dict.fromkeys(
            match[1] for span in (reply.get('evidence') or {}).values()
            if (match := QUANTITY_REF.fullmatch(span['ref']))
        ))
        self.pair = quantities if reply['status'] == 'answered' and reply.get('route') == 'IQ-list' and len(quantities) == 2 else ()
        return reply

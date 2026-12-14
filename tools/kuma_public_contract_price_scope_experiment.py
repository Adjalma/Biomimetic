"""Clear an implied commercial item when the user moves to the contract as a whole."""

import re

from tools.kuma_public_contract_current_experiment import ITEM
from tools.kuma_public_contract_partial_experiment import PRICE
from tools.kuma_public_contract_price_followup_experiment import answer_public_price_followup


CONTRACT_WIDE = re.compile(r'\b(?:vigência|vigente|duração contratual|prorrogação|contrato como um todo|'
                           r'prazo (?:geral |máximo )?(?:de |para o |para )?pagamento|'
                           r'(?:local|endereço)\b[^.!?]{0,42}\b(?:execução|executar|entrega|entregar)|'
                           r'(?:recebimento|ateste|aceite)\s+(?:provisóri[oa]|definitiv[oa]))\b', re.I)


def answer_price_scope(chat, question):
    text = ' '.join(question.split())
    if not ITEM.search(text) and not PRICE.search(text) and CONTRACT_WIDE.search(text):
        chat.last_item, chat.last_items = None, ()
    return answer_public_price_followup(chat, question)

"""Resolve a short plural reference in an explicit quantity comparison."""

import re

from tools.kuma_quantity_pair_memory_experiment import QuantityPairMemory


PRONOUN = re.compile(r'\bentre\s+eles\b', re.I)
COMPARISON = re.compile(r'\b(?:diferença|compare|comparação)\b', re.I)


class QuantityPairPronounMemory(QuantityPairMemory):
    def __call__(self, chat, question):
        if COMPARISON.search(question):
            question = PRONOUN.sub('entre esses dois itens', question)
        return super().__call__(chat, question)

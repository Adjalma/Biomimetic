"""Learnable text features for Kuma's experimental contract question selector."""
import hashlib
import re
import unicodedata

import torch
from torch import nn
from torch.nn import functional as F

from .contract_conversation import ROUTES, question_vector


LEXICAL_WIDTH = 1024


def lexical_features(question):
    text = unicodedata.normalize('NFKD', question.casefold())
    text = ''.join(char for char in text if not unicodedata.combining(char))
    words = re.findall(r'[a-z]+|[0-9]+', text)
    vector = torch.zeros(LEXICAL_WIDTH)
    for word in words:
        word = '#' if word.isdigit() else word
        padded = '^' + word + '$'
        pieces = [padded, *(padded[i:i + 3] for i in range(len(padded) - 2))]
        for piece in pieces:
            digest = hashlib.blake2s(piece.encode(), digest_size=4).digest()
            idx = int.from_bytes(digest, 'little') % LEXICAL_WIDTH
            vector[idx] += 1 if digest[-1] & 1 else -1
    return F.normalize(vector, dim=0)


def hybrid_question_vector(encoder, question):
    return torch.cat((question_vector(encoder, question), lexical_features(question)))


def hybrid_selector(encoder):
    sight = 2 * encoder.cfg.width + LEXICAL_WIDTH
    return nn.Linear(sight, len(ROUTES))

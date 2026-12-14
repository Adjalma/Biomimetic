"""Explore several native continuations while preserving valid Portuguese UTF-8."""
from copy import copy
from dataclasses import dataclass

import torch

from .model import ByteCodec
from .utf8_decoding import Utf8Continuation


@dataclass(frozen=True)
class BeamDraft:
    text: str
    score: float
    ended: bool


@torch.inference_mode()
def beam_drafts(model, prompt, limit, *, width=4, minimum_bytes=12):
    """Return likelihood-ranked drafts without supplying the expected action or words."""
    ids = [ByteCodec.bos, *ByteCodec.encode(prompt)]
    if not 0 <= minimum_bytes <= limit or not 1 <= width <= 8 or limit < 1:
        raise ValueError('Invalid beam budget')
    if len(ids) + limit > model.cfg.context:
        raise ValueError('Prompt and output exceed the model context')
    model.eval()
    device = model.embedding.weight.device
    logits, caches = model.forward_cached(torch.tensor([ids], device=device))
    previous = torch.zeros(1, device=device)
    paths = [((), Utf8Continuation())]
    finished = []

    def length_penalty(length):
        return ((5 + length) / 6) ** 0.7

    def archive(tokens, score, ended):
        normalized = score / length_penalty(len(tokens))
        finished.append(BeamDraft(ByteCodec.decode(tokens), normalized, ended))

    for step in range(limit):
        probabilities = logits[:, -1, :].float().log_softmax(-1)
        allowed = torch.stack([utf8.allowed_logits(row, limit-step)
                               for row, (_, utf8) in zip(probabilities, paths)])
        ranked = allowed + previous.unsqueeze(-1)
        if step >= minimum_bytes:
            for (tokens, utf8), score in zip(paths, ranked[:, ByteCodec.eos].tolist()):
                if not utf8.pending and score != -float('inf'):
                    archive(tokens, score, True)
        ranked[:, ByteCodec.eos] = -torch.inf
        previous, flat = ranked.flatten().topk(width)
        finite = previous.isfinite()
        previous, flat = previous[finite], flat[finite]
        if not len(flat):
            break
        if len(finished) >= width:
            finished.sort(key=lambda draft: draft.score, reverse=True)
            del finished[width:]
            if float(previous[0]) / length_penalty(limit) <= finished[-1].score:
                break
        parents, tokens = flat.div(model.cfg.vocab, rounding_mode='floor'), flat % model.cfg.vocab
        advanced = []
        for parent, token in zip(parents.tolist(), tokens.tolist()):
            prefix, utf8 = paths[parent]
            utf8 = copy(utf8)
            utf8.consume(token - 3)
            advanced.append(((*prefix, token), utf8))
        paths = advanced
        if step + 1 == limit:
            for (tokens, _), score in zip(paths, previous.tolist()):
                archive(tokens, score, False)
            break
        caches = [(key.index_select(0, parents), value.index_select(0, parents))
                  for key, value in caches]
        logits, caches = model.forward_cached(tokens.unsqueeze(-1), caches)
    return sorted(finished, key=lambda result: result.score, reverse=True)[:width]

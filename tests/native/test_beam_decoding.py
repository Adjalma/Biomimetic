from types import SimpleNamespace

import torch

from kuma_native.beam_decoding import beam_drafts
from kuma_native.model import ByteCodec, ModelConfig


class ByteFixture:
    cfg = ModelConfig()
    embedding = SimpleNamespace(weight=torch.zeros(1))

    def eval(self):
        return self

    def forward_cached(self, ids, caches=None):
        logits = torch.full((len(ids), 1, self.cfg.vocab), -60.)
        if caches is None:
            positions = torch.zeros(len(ids), dtype=torch.long)
            logits[:, 0, ByteCodec.encode('á')[0]] = 8
            logits[:, 0, ByteCodec.encode('a')[0]] = 7
            logits[:, 0, 0x80 + 3] = 11
        else:
            positions = caches[0][0].squeeze(-1) + 1
            for index, last in enumerate(ids[:, -1].tolist()):
                if last == ByteCodec.encode('á')[0]:
                    logits[index, 0, ByteCodec.encode('á')[1]] = 8
                elif int(positions[index]) < 3 and last != ByteCodec.encode('.')[0]:
                    logits[index, 0, ByteCodec.encode('.')[0]] = 8
                else:
                    logits[index, 0, ByteCodec.eos] = 8
        marker = positions.unsqueeze(-1)
        return logits, [(marker, marker)]


def test_beam_follows_ranked_utf8_continuations():
    drafts = beam_drafts(ByteFixture(), 'Resposta:', 8, width=2, minimum_bytes=2)
    assert [draft.text for draft in drafts] == ['á.', 'a.']
    assert all(draft.ended for draft in drafts)


def test_beam_respects_byte_budget_at_end():
    drafts = beam_drafts(ByteFixture(), 'Resposta:', 2, width=2, minimum_bytes=2)
    assert [draft.text for draft in drafts] == ['á', 'a.']
    assert all(not draft.ended for draft in drafts)

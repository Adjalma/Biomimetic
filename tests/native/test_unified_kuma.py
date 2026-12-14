"""Regression checks for routed weights and retry isolation."""

import torch
from torch.nn import functional as F

from kuma_native.model import ModelConfig
from kuma_native.unified import RoutedLM, UnifiedKuma
from tools.train_gps_workflow_writer import Case


def test_expansion_bands_apply_to_cached_and_uncached_forward():
    model = RoutedLM(ModelConfig(width=16, heads=2, layers=1, hidden=24, context=32)).eval()
    model.install_routes({
        'inherited_width': 8,
        'bands': {'primary': {0: (8, 16)}, 'secondary': {0: (16, 24)}},
        'adapters': {},
    })
    block = model.blocks[0]
    value = torch.randn(2, 4, 16)
    ids = torch.randint(3, model.cfg.vocab, (1, 6))

    def expected(start, stop):
        part = slice(start, stop)
        hidden = F.silu(F.linear(value, block.gate.weight[part])) * F.linear(value, block.up.weight[part])
        return F.linear(hidden, block.down.weight[:, part])

    for band, response in ((None, expected(0, 8)), ('primary', expected(0, 16)),
                           ('secondary', expected(0, 8) + expected(16, 24))):
        with model.active('writer', band):
            assert torch.equal(block.feed_forward(value), response)
            uncached = model(ids)
            cached, state = model.forward_cached(ids[:, :-1])
            last, _ = model.forward_cached(ids[:, -1:], state)
            assert torch.allclose(torch.cat((cached, last), dim=1), uncached, atol=1e-6)
    assert torch.equal(block.feed_forward(value), expected(0, 8))


def test_retry_preserves_accepted_responses_and_routes_remaining_cases():
    runtime = object.__new__(UnifiedKuma)
    runtime.metadata = {'writer_retry_routes': {'conflict': 'conflict'}}
    cases = [Case(key, 'fictício', group, key, '', {})
             for key, group in (('preserved', 1), ('pending', 1), ('different', 0))]
    calls = []

    def simulate(rows, _, *, band=None):
        keys = [row.key for row in rows]
        calls.append((band, keys))
        return {key: {'answer': key if key == 'preserved' or band == 'conflict' else None} for key in keys}

    runtime.evaluate_writer = simulate
    result = runtime.write(cases, None, ('confirmed', 'conflict'))
    assert calls == [(None, ['preserved', 'pending', 'different']), ('conflict', ['pending'])]
    assert result['answers'] == {'preserved': {'answer': 'preserved'}, 'pending': {'answer': 'pending'},
                                 'different': {'answer': None}}

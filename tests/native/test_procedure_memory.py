import pytest
import torch

from kuma_native.model import ModelConfig, NativeLM
from kuma_native.procedure_memory import ProcedureMemory
from tools.benchmark_memory_placement import FeedForwardReadout, placed


@pytest.mark.parametrize('attention', [True, False])
def test_opt_in_memory_preserves_the_default_and_binds_actions_to_slots(attention):
    torch.manual_seed(81)
    model = NativeLM(ModelConfig(width=16, hidden=32, layers=1, heads=2)).eval()
    sample = torch.tensor([[1, 9, 22, 35]])
    with torch.no_grad():
        old = model(sample)
    model.norm = ProcedureMemory(model.norm, 16, 8, 10, attention=attention)
    with torch.no_grad(), model.norm.activate((1, 7)):
        torch.testing.assert_close(model(sample), old, rtol=0, atol=0)
        model.norm.out.weight.fill_(0.13)
        first = model(sample)
        _, cache = model.forward_cached(sample[:, :-1])
        cached, _ = model.forward_cached(sample[:, -1:], cache)
        torch.testing.assert_close(cached[:,0], first[:,-1])
    with torch.no_grad(), model.norm.activate((7, 1)):
        assert not torch.equal(model(sample), first)
    with torch.no_grad():
        torch.testing.assert_close(model(sample), old, rtol=0, atol=0)


def test_last_feed_forward_memory_matches_cached_inference_and_isolates_prior_route():
    torch.manual_seed(28)
    model = NativeLM(ModelConfig(width=16, hidden=32, layers=2, heads=2)).eval()
    sample = torch.tensor([[1, 9, 22, 35]])
    last = model.blocks[-1]
    inputs = []
    hook = last.ffn_norm.register_forward_pre_hook(lambda _, args: inputs.append(args[0]))
    with torch.no_grad():
        old = model(sample)
    hook.remove()
    memory = ProcedureMemory(last.ffn_norm, 16, 8, 10, attention=True)
    targets = (1, 7)
    with torch.no_grad():
        memory.out.weight.normal_()
        expected = model.output(FeedForwardReadout(memory, last, model.norm).features(inputs[0], targets))
        with placed(model, memory, 'last_ffn'):
            torch.testing.assert_close(model(sample), old, rtol=0, atol=0)
            with memory.activate(targets):
                torch.testing.assert_close(model(sample), expected, rtol=0, atol=0)
                _, cache = model.forward_cached(sample[:, :-1])
                cached, _ = model.forward_cached(sample[:, -1:], cache)
                torch.testing.assert_close(cached[:, 0], expected[:, -1])
        torch.testing.assert_close(model(sample), old, rtol=0, atol=0)

import pytest
import torch

from kuma_native.model import ModelConfig, NativeLM
from kuma_native.procedure_expert import ProcedureExpert


@pytest.mark.parametrize('gated', [False, True])
def test_procedure_path_preserves_default_behavior_and_cached_decode(gated):
    torch.manual_seed(181)
    model = NativeLM(ModelConfig(width=16, hidden=32, layers=1, heads=2)).eval()
    sample = torch.tensor([[1, 9, 18, 22]])
    with torch.no_grad():
        reference = model(sample)
    model.norm = ProcedureExpert(model.norm, 16, 4, gated=gated)
    assert sum(p.numel() for p in model.norm.parameters() if p.requires_grad) == 3 * 16 * 4
    with model.norm.activate(), torch.no_grad():
        torch.testing.assert_close(model(sample), reference, rtol=0, atol=0)
        model.norm.project_out.weight.fill_(0.15)
        active = model(sample)
        _, cache = model.forward_cached(sample[:, :-1])
        cached, _ = model.forward_cached(sample[:, -1:], cache)
        assert not torch.equal(active, reference)
        torch.testing.assert_close(cached[:, 0], active[:, -1])
    with torch.no_grad():
        torch.testing.assert_close(model(sample), reference, rtol=0, atol=0)


def test_expert_restores_inactive_scope_after_error():
    model = NativeLM(ModelConfig(width=16, hidden=32, layers=1, heads=2)).eval()
    model.norm = ProcedureExpert(model.norm, 16, 4, gated=True)
    sample = torch.randn(1, 2, 16)
    with torch.no_grad():
        model.norm.project_out.weight.fill_(0.25)
        expected = model.norm(sample)
        with pytest.raises(RuntimeError), model.norm.activate():
            assert not torch.equal(expected, model.norm(sample))
            raise RuntimeError('interrupted request')
        torch.testing.assert_close(model.norm(sample), expected, rtol=0, atol=0)

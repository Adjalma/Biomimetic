import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.model import ModelConfig, NativeLM


def test_split_and_shared_writers_match_budgets_and_preserve_old_predictions():
    model = NativeLM(ModelConfig(width=16, hidden=32, layers=1, heads=2)).eval()
    ids = torch.tensor([[1, 7, 20]])
    norm = model.norm
    baseline = model(ids).detach()
    counts = []
    for routes in ((0, 0, 0, 0), (0, 1, 2, 3)):
        model.norm = ConditionedProcedure(norm, 16, 8, routes)
        counts.append(sum(p.numel() for p in model.norm.parameters() if p.requires_grad))
        with torch.no_grad(), model.norm.activate(1):
            torch.testing.assert_close(model(ids), baseline, rtol=0, atol=0)
            model.norm.outputs[routes[1]].weight.fill_(0.25)
            assert not torch.equal(model(ids), baseline)
        with torch.no_grad():
            torch.testing.assert_close(model(ids), baseline, rtol=0, atol=0)
    assert counts[0] == counts[1]


def test_conditioned_batch_runs_each_prompt_with_its_own_action():
    torch.manual_seed(234)
    model = NativeLM(ModelConfig(width=16, hidden=32, layers=1, heads=2, context=64)).eval()
    branch = ConditionedProcedure(model.norm, 16, 8, (0, 1, 2, 3))
    model.norm = branch
    with torch.no_grad():
        for layer in branch.outputs:
            layer.weight.normal_(std=0.2)
    prompts = ['Faça a ET.', 'Revise esta PPU.', 'Dê a unidade.']
    actions = (3, 0, 3)
    reference = []
    for prompt, action in zip(prompts, actions):
        with branch.activate(action):
            reference.append(model.generate(prompt, 12, valid_utf8=True))
    with branch.activate_batch(actions):
        assert model.generate_many(prompts, 12, valid_utf8=True) == reference

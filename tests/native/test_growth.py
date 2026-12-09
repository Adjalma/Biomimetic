from dataclasses import replace
from hashlib import sha256
import json
import subprocess
import sys

import pytest
import torch

from kuma_native.data import episodes, read_examples
from kuma_native.growth import GrowthPolicy, evolve, expand, growth_reason, parameter_count
from kuma_native.learning import optimizer_for, supervised_step
from kuma_native.model import ModelConfig, NativeLM
from kuma_native.selection import compare


def small():
    torch.manual_seed(81)
    return NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))


def test_expand_preserves_predictions_old_weights_and_enables_new_neurons(dataset):
    model = small().eval()
    before = {k: v.clone() for k, v in model.state_dict().items()}
    larger = expand(model, 16, 100_000)
    assert parameter_count(larger) == parameter_count(model) + 3 * 16 * 16
    prompt = torch.randint(3, 259, (3, 24))
    torch.testing.assert_close(model(prompt), larger(prompt), rtol=1e-5, atol=1e-7)
    assert all(torch.equal(v, before[k]) for k, v in model.state_dict().items())
    assert torch.count_nonzero(larger.blocks[0].down.weight[:, 32:]) == 0
    path, root = dataset
    support, _ = episodes(read_examples(path, root, True), "train")[0]
    optimizer = optimizer_for(larger, "adamw", .001)
    for _ in range(3): supervised_step(larger, support, optimizer)
    assert torch.count_nonzero(larger.blocks[0].down.weight[:, 32:]) > 0
    assert len(optimizer.state) > 0
    assert all(int(s["step"]) == 3 for s in optimizer.state.values())
    assert all(torch.equal(v, before[k]) for k, v in model.state_dict().items())


def test_growth_policy_does_not_expand_unconditionally():
    model = small()
    policy = GrowthPolicy(extra_hidden=16)
    assert growth_reason(model, [2, 1.8, 1.5], 0, policy) == "still_learning"
    assert growth_reason(model, [2, 2, 2], 0, policy) == "plateau_candidate"
    assert growth_reason(model, [.01, .01, .01], 0, policy) == "loss_already_below_threshold"
    assert growth_reason(model, [2], 0, policy) == "insufficient_history"
    assert growth_reason(model, [2, 2, 2], 1, policy) == "attempt_budget_exhausted"
    assert growth_reason(model, [2, 2, 2], 0, replace(policy, max_parameters=1)) == "parameter_budget_exceeded"
    with pytest.raises(ValueError): expand(model, 16, parameter_count(model))
    with pytest.raises(ValueError): GrowthPolicy(extra_hidden=0)
    with pytest.raises(ValueError): growth_reason(model, [float("nan")], 0, policy)


def test_experiment_rejects_unhelpful_growth_and_preserves_parent(dataset, tmp_path):
    path, root = dataset
    examples = read_examples(path, root, True)
    model = small()
    original = {k: v.clone() for k, v in model.state_dict().items()}
    # Taxa ínfima produz estagnação real, sem simular métricas ou decisões.
    report = evolve(model, examples, tmp_path / "run", GrowthPolicy(extra_hidden=16),
                    rounds=3, steps_per_round=1, lr=1e-10)
    assert report["growth_attempts"] == 1
    attempt = next(r for r in report["rounds"] if r["growth_attempted"])
    assert "structural_control_decision" in attempt and not attempt["growth_accepted"]
    selected, _ = NativeLM.load(tmp_path / "run/selected.pt")
    assert selected.cfg == model.cfg
    assert all(torch.equal(v, original[k]) for k, v in selected.state_dict().items())
    assert all(torch.equal(v, original[k]) for k, v in model.state_dict().items())
    assert not report["test_used_for_selection"] and not report["gps_modified"]


def test_structural_comparison_keeps_context_and_tokenizer(dataset):
    path, root = dataset
    ex = read_examples(path, root, True)
    model = small()
    larger = expand(model, 16, 100_000)
    assert compare(model, larger, ex, allow_structural_growth=True)["structural_comparison"]
    other_context = NativeLM(replace(model.cfg, context=128))
    with pytest.raises(ValueError): compare(model, other_context, ex, allow_structural_growth=True)


def test_cli_adamw_and_evolution(dataset, tmp_path):
    path, root = dataset
    trained = tmp_path / "trained"
    cmd = [sys.executable, "-m", "kuma_native", "train", "--dataset", str(path),
           "--source-root", str(root), "--output", str(trained), "--iterations", "2",
           "--method", "supervised-adamw", "--allow-synthetic-test"]
    subprocess.run(cmd, check=True, capture_output=True, timeout=30)
    report = json.loads((trained / "report.json").read_text())
    assert report["learning_rate"] == .001 and report["method"] == "supervised-adamw"
    parent = trained / "model.pt"
    digest = sha256(parent.read_bytes()).hexdigest()
    evolved = tmp_path / "evolved"
    subprocess.run([sys.executable, "-m", "kuma_native", "evolve", "--checkpoint", str(parent),
                    "--dataset", str(path), "--source-root", str(root), "--output", str(evolved),
                    "--rounds", "1", "--steps-per-round", "1", "--allow-synthetic-test"],
                   check=True, capture_output=True, timeout=30)
    assert json.loads((evolved / "report.json").read_text())["parent_checkpoint_sha256"] == digest
    assert sha256(parent.read_bytes()).hexdigest() == digest

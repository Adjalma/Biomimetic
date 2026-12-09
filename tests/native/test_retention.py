from dataclasses import replace

import pytest
import torch

from kuma_native.data import episodes, read_examples
from kuma_native.model import ModelConfig, NativeLM
from kuma_native.retention import measure, train_stage, trajectory


def test_replay_changes_clone_without_training_query(dataset):
    path, root = dataset
    episodes_ = episodes(read_examples(path, root, True), "train")
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    previous = {k: v.clone() for k, v in model.state_dict().items()}
    candidate, report = train_stage(model, episodes_[1][0], [episodes_[0][0]], 6, .1)
    assert report["new_steps"] == report["replay_steps"] == 3
    assert report["target_tokens_seen"] > 0
    assert all(torch.equal(v, previous[k]) for k, v in model.state_dict().items())
    assert any(not torch.equal(v, previous[k]) for k, v in candidate.state_dict().items())
    with pytest.raises(ValueError): train_stage(model, episodes_[0][1], [], 1, .1)
    with pytest.raises(ValueError): train_stage(model, episodes_[0][0], [[]], 1, .1)
    with pytest.raises(ValueError): train_stage(model, episodes_[0][0], [], 0, .1)


def test_measure_checks_generated_output_and_preserves_mode(dataset):
    path, root = dataset
    _, query = episodes(read_examples(path, root, True), "train")[0]
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32)).train()
    result = measure(model, query)
    assert model.training
    assert result["exact_match"] == sum(p["expected"] == p["generated"] for p in result["predictions"]) / len(query)
    with pytest.raises(ValueError): measure(model, [replace(query[0], prompt="a" * 256)])


def test_longitudinal_metrics_have_observed_tasks_only(dataset):
    path, root = dataset
    tasks = [(str(i), s, q) for i, (s, q) in enumerate(episodes(read_examples(path, root, True), "train"))]
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    report = trajectory(model, tasks, steps=2, lr=.1, replay=True)
    assert set(report["stages"][0]["scores"]) == {"0"}
    assert set(report["stages"][1]["scores"]) == {"0", "1"}
    old_best = max(s["scores"]["0"]["exact_match"] for s in report["stages"])
    assert report["old_tasks_mean_forgetting"] == old_best - report["stages"][-1]["scores"]["0"]["exact_match"]
    assert report["stages"][-1]["replay_steps"] == 1
    with pytest.raises(ValueError): trajectory(model, tasks[:1], 2, .1, True)

from dataclasses import replace
import json

import pytest
import torch

from kuma_native.model import ModelConfig, NativeLM
from kuma_native.pilot import PilotConfig, train


def test_resume_matches_uninterrupted_optimizer_and_weights(dataset, tmp_path):
    path, root = dataset
    cfg = ModelConfig(width=16, layers=1, heads=2, hidden=32)
    plan = PilotConfig(batch_size=2, accumulation=2, checkpoint_every=2)
    full = train(path, root, tmp_path / "full", cfg, plan, total_steps=4, allow_synthetic=True)
    part = train(path, root, tmp_path / "part", cfg, plan, total_steps=2, allow_synthetic=True)
    checkpoint = tmp_path / "part" / part["last_checkpoint"]
    resumed = train(path, root, tmp_path / "resumed", cfg, plan, total_steps=4,
                    resume=checkpoint, allow_synthetic=True)
    a, _ = NativeLM.load(tmp_path / "full/model.pt")
    b, _ = NativeLM.load(tmp_path / "resumed/model.pt")
    for av, bv in zip(a.parameters(), b.parameters()):
        torch.testing.assert_close(av, bv, rtol=0, atol=0)
    assert full["final_validation"] == resumed["final_validation"]
    assert resumed["start_step"] == 2
    assert resumed["parent_checkpoint_sha256"] and not resumed["test_used"]
    state = torch.load(tmp_path / "resumed" / resumed["last_checkpoint"], weights_only=True)
    assert all(int(s["step"]) == 4 for s in state["optimizer"]["state"].values())
    with pytest.raises(ValueError):
        train(path, root, tmp_path / "bad", cfg, replace(plan, learning_rate=.002),
              total_steps=4, resume=checkpoint, allow_synthetic=True)


def test_pilot_rejects_context_overflow_and_dataset_changed_on_resume(dataset, tmp_path):
    path, root = dataset
    with pytest.raises(ValueError, match="contexto"):
        train(path, root, tmp_path / "overflow", ModelConfig(context=8), total_steps=1, allow_synthetic=True)
    config = ModelConfig(width=16, layers=1, heads=2, hidden=32)
    result = train(path, root, tmp_path / "ok", config, total_steps=1, allow_synthetic=True)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["prompt"] += "!"
    path.write_text("\n".join(json.dumps(row) for row in rows))
    with pytest.raises(ValueError, match="incompatível"):
        train(path, root, tmp_path / "changed", config, total_steps=2,
              resume=tmp_path / "ok" / result["last_checkpoint"], allow_synthetic=True)


def test_mixed_precision_attention_keeps_compatible_dtypes():
    from kuma_native.model import rotary
    x = torch.randn(1, 2, 4, 8).to(torch.bfloat16)
    assert rotary(x).dtype == x.dtype
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    with torch.autocast("cpu", dtype=torch.bfloat16):
        value = model(torch.tensor([[1, 3, 4, 5]]))
        assert torch.isfinite(value).all()
        value.float().square().mean().backward()
    assert all(p.grad is not None and torch.isfinite(p.grad).all() for p in model.parameters())


def test_gpu_modes_do_not_fall_back_silently(dataset, tmp_path):
    path, root = dataset
    with pytest.raises(ValueError, match="FP16"):
        train(path, root, tmp_path / "fp16-cpu", ModelConfig(), precision="fp16")
    with pytest.raises(ValueError, match="Paralelismo"):
        train(path, root, tmp_path / "parallel-cpu", ModelConfig(), data_parallel=True)


def test_time_budget_saves_a_resumable_checkpoint(dataset, tmp_path):
    path, root = dataset
    report = train(path, root, tmp_path / "limited", ModelConfig(width=16, layers=1, heads=2, hidden=32),
                   total_steps=100, max_seconds=1e-9, allow_synthetic=True)
    assert report["stopped_by_time_limit"] and report["total_steps"] == 1
    assert report["requested_total_steps"] == 100
    checkpoint = tmp_path / "limited" / report["last_checkpoint"]
    assert checkpoint.exists()
    state = torch.load(checkpoint, weights_only=True)
    assert state["step"] == state["optimizer_updates"] == 1

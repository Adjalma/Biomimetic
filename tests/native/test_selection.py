"""Seleção deve rejeitar estagnação/regressão e preservar os dois modelos."""

from dataclasses import replace
import json
import subprocess
import sys

import pytest
import torch

from kuma_native.data import read_examples
from kuma_native.model import ModelConfig, NativeLM
from kuma_native.selection import compare


def test_identity_rejected_and_test_split_ignored(dataset):
    path, root = dataset
    examples = read_examples(path, root, True)
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    state = {k: v.clone() for k, v in model.state_dict().items()}
    report = compare(model, model, examples)
    assert not report["eligible_for_research"]
    assert report["reasons"] == ["insufficient_validation_gain"]
    assert report["relative_gain"] == 0
    changed = [replace(e, target="x" * 3000) if e.split == "test" else e for e in examples]
    assert compare(model, model, changed) == report
    assert all(torch.equal(v, state[k]) for k, v in model.state_dict().items())


def test_family_regression_cannot_be_hidden_by_average(dataset, monkeypatch):
    path, root = dataset
    examples = read_examples(path, root, True)
    # Métricas controladas testam a decisão, não demonstram aprendizado real.
    validation = [e for e in examples if e.split == "validation"]
    examples += [replace(e, family="retention-family") for e in validation]
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    values = iter([2., 2.1, 2., 1.])
    def measured(*args):
        value = next(values)
        return {"query_loss_before": value, "query_loss_after": value, "tasks": 1}
    monkeypatch.setattr("kuma_native.selection.evaluate", measured)
    report = compare(model, model, examples)
    assert report["relative_gain"] > 0.2
    assert report["reasons"] == ["family_regression"]
    assert not report["eligible_for_research"]


def test_selection_validation_and_cli(dataset, tmp_path):
    path, root = dataset
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    with pytest.raises(ValueError): compare(model, model, [])
    examples = read_examples(path, root, True)
    with pytest.raises(ValueError): compare(model, model, examples, min_relative_gain=float("nan"))
    with pytest.raises(ValueError): compare(model, model, examples, max_family_regression=-1)
    with pytest.raises(ValueError): compare(model, NativeLM(), examples)
    checkpoint = tmp_path / "model.pt"
    model.save(checkpoint, {})
    report_path = tmp_path / "decision.json"
    cmd = [sys.executable, "-m", "kuma_native", "compare", "--incumbent", str(checkpoint),
           "--candidate", str(checkpoint), "--dataset", str(path), "--source-root", str(root),
           "--output", str(report_path), "--allow-synthetic-test"]
    subprocess.run(cmd, check=True, capture_output=True, timeout=30)
    report = json.loads(report_path.read_text())
    assert not report["eligible_for_research"] and not report["model_updated"]
    assert report["incumbent_sha256"] == report["candidate_sha256"]
    assert subprocess.run(cmd, capture_output=True, timeout=30).returncode != 0
    generated = subprocess.run([sys.executable, "-m", "kuma_native", "generate",
                               "--checkpoint", str(checkpoint), "--prompt", "teste", "--limit", "4"],
                              check=True, capture_output=True, text=True, timeout=30)
    assert json.loads(generated.stdout)["model"] == "KUMA"

"""Retenção: fontes recuperáveis, replay sem vazamento e pai preservado."""

from dataclasses import replace
from hashlib import sha256
import json
import subprocess
import sys

import pytest
import torch

from kuma_native.data import read_examples
from kuma_native.memory import snapshot, with_replay
from kuma_native.model import ModelConfig, NativeLM


def test_snapshot_survives_source_removal_and_detects_corruption(dataset, tmp_path):
    path, root = dataset
    original = read_examples(path, root, True)
    output = tmp_path / "snapshot"
    manifest = snapshot(path, root, output, True)
    (root / original[0].source).unlink()
    frozen = read_examples(output / "examples.jsonl", output, True)
    assert len(frozen) == manifest["examples"] == len(original)
    assert frozen[0].target == original[0].target
    assert sha256((output / "examples.jsonl").read_bytes()).hexdigest() == manifest["dataset_sha256"]
    (output / frozen[0].source).write_text("alterado")
    with pytest.raises(ValueError, match="Hash"):
        read_examples(output / "examples.jsonl", output, True)


def test_replay_rejects_heldout_data_duplicates_and_cross_dataset_leaks(dataset):
    path, root = dataset
    examples = read_examples(path, root, True)
    memory = [e for e in examples if e.family == "toy-a"]
    current = [e for e in examples if e.family != "toy-a"]
    assert len(with_replay(current, memory)) == len(examples)
    with pytest.raises(ValueError): with_replay(current, [])
    with pytest.raises(ValueError): with_replay(current, [e for e in examples if e.split == "test"])
    with pytest.raises(ValueError, match="ID duplicado"): with_replay(examples, memory)
    with pytest.raises(ValueError, match="Vazamento"):
        with_replay(current, [replace(e, family="toy-c") for e in memory])


def test_continual_training_rehearses_memory_preserves_parent_and_snapshots(dataset, tmp_path):
    path, root = dataset
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    memory = root / "memory.jsonl"
    memory.write_text("\n".join(json.dumps(r) for r in rows if r["family"] == "toy-a"))
    path.write_text("\n".join(json.dumps(r) for r in rows if r["family"] != "toy-a"))
    parent = tmp_path / "parent.pt"
    torch.manual_seed(32)
    model = NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32))
    model.save(parent, {})
    parent_hash = sha256(parent.read_bytes()).hexdigest()
    output = tmp_path / "child"
    cmd = [sys.executable, "-m", "kuma_native", "train", "--dataset", str(path),
           "--source-root", str(root), "--replay-dataset", str(memory),
           "--replay-source-root", str(root), "--resume", str(parent),
           "--output", str(output), "--iterations", "2", "--inner-steps", "1",
           "--allow-synthetic-test"]
    subprocess.run(cmd, capture_output=True, check=True, timeout=60)
    report = json.loads((output / "report.json").read_text())
    assert report["replay_examples"] == 4 and report["optimizer_steps"] == 4
    assert report["parent_checkpoint_sha256"] == parent_hash == sha256(parent.read_bytes()).hexdigest()
    child, metadata = NativeLM.load(output / "model.pt")
    assert child.cfg == model.cfg  # checkpoint define arquitetura ao continuar
    assert any(not torch.equal(a, b) for a, b in zip(model.parameters(), child.parameters()))
    assert metadata["replay_dataset_sha256"] == sha256(memory.read_bytes()).hexdigest()
    frozen = tmp_path / "frozen"
    freeze = [sys.executable, "-m", "kuma_native", "snapshot", "--dataset", str(memory),
              "--source-root", str(root), "--output", str(frozen), "--allow-synthetic-test"]
    subprocess.run(freeze, capture_output=True, check=True, timeout=30)
    assert len(read_examples(frozen / "examples.jsonl", frozen, True)) == 4
    assert subprocess.run(freeze, capture_output=True, timeout=30).returncode != 0

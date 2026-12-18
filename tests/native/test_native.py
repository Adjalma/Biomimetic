"""Propriedades de aprendizado/isolamento, não aprovação de qualidade contratual."""

from dataclasses import replace
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys

import pytest
import torch

from kuma_native.data import batch, episodes, read_examples
from kuma_native.grounded_reply import exact_reply_prefix
from kuma_native.learning import adapt, evaluate, loss, reptile_step
from kuma_native.model import ByteCodec, ModelConfig, NativeLM
from kuma_native.gguf_export import export_gguf
from kuma_native.__main__ import deny_network


def tiny() -> NativeLM:
    torch.manual_seed(14)
    return NativeLM(ModelConfig(width=32, layers=1, heads=4, hidden=64, context=192))


def test_unicode_roundtrip() -> None:
    text = "Medição, ação, saúde — 20 m² 🧠"
    assert ByteCodec.decode(ByteCodec.encode(text)) == text


def test_causality_and_context() -> None:
    model = tiny().eval()
    a = torch.tensor([[1, 20, 30, 40]])
    b = torch.tensor([[1, 20, 80, 90]])
    torch.testing.assert_close(model(a)[:, :2], model(b)[:, :2])
    with pytest.raises(ValueError):
        model(torch.zeros(1, 193, dtype=torch.long))


def test_prompt_mask_and_overflow(dataset) -> None:
    path, root = dataset
    ex = read_examples(path, root, True)[:2]
    x, y = batch(ex, 192, torch.device("cpu"))
    for i, e in enumerate(ex):
        n = len(ByteCodec.encode(e.prompt))
        assert (y[i, :n] == -100).all()
        assert y[i, n] == ByteCodec.encode(e.target)[0]
    with pytest.raises(ValueError, match="truncamento"):
        batch(ex, 4, torch.device("cpu"))
    with pytest.raises(ValueError):
        batch([], 192, torch.device("cpu"))


def test_real_gradient_and_parent_preserved(dataset) -> None:
    path, root = dataset
    support, query = episodes(read_examples(path, root, True), "train")[0]
    model = tiny()
    old = {k: v.clone() for k, v in model.state_dict().items()}
    before = float(loss(model, support).detach())
    fast = adapt(model, support, 15, 0.15)
    assert float(loss(fast, support).detach()) < before - 0.2
    assert all(torch.equal(v, old[k]) for k, v in model.state_dict().items())
    assert any(not torch.equal(v, old[k]) for k, v in fast.state_dict().items())
    evaluate(model, [(support, query)])
    assert all(torch.equal(v, old[k]) for k, v in model.state_dict().items())


def test_reptile_uses_support_not_query_and_is_order_independent(dataset) -> None:
    path, root = dataset
    tasks = episodes(read_examples(path, root, True), "train")
    a, b, c = tiny(), tiny(), tiny()
    old = {k: v.clone() for k, v in a.state_dict().items()}
    report = reptile_step(a, tasks)
    changed_queries = [(s, [replace(e, target="COMPLETAMENTE DIFERENTE") for e in q]) for s, q in tasks]
    reptile_step(b, changed_queries)
    reptile_step(c, list(reversed(tasks)))
    assert report["weight_delta_l2"] > 0
    assert any(not torch.equal(v, old[k]) for k, v in a.state_dict().items())
    for av, bv, cv in zip(a.parameters(), b.parameters(), c.parameters()):
        torch.testing.assert_close(av, bv, rtol=0, atol=0)
        torch.testing.assert_close(av, cv)


def test_checkpoint_and_gguf(dataset, tmp_path) -> None:
    model = tiny()
    path = tmp_path / "m.pt"
    model.save(path, {"purpose": "test", "production_ready": True})
    reloaded, meta = NativeLM.load(path)
    assert meta["production_ready"] is False
    assert meta["pretrained_weights"] is False
    inp = torch.tensor([[1, 34, 56]])
    torch.testing.assert_close(model(inp), reloaded(inp), rtol=0, atol=0)
    target = tmp_path / "m.gguf"
    export_gguf(model, target)
    magic, version, count, _ = struct.unpack("<4sIQQ", target.read_bytes()[:24])
    assert (magic, version, count) == (b"GGUF", 3, 12)
    assert len(target.read_bytes()) > sum(p.numel() for p in model.parameters()) * 4


def test_no_implicit_generation_readiness() -> None:
    model = tiny()
    assert isinstance(model.generate("teste", 4), str)
    with pytest.raises(ValueError):
        model.generate("teste", 192)


def test_batched_greedy_matches_individual_prompts() -> None:
    torch.manual_seed(628)
    model = NativeLM(ModelConfig(context=64))
    prompts = ['ET', 'Verifique a medição.', '']
    for utf8 in (False, True):
        expected = [model.generate(prompt, 9, valid_utf8=utf8) for prompt in prompts]
        assert model.generate_many(prompts, 9, valid_utf8=utf8) == expected


def test_exact_reply_checker_keeps_greedy_utf8_text_and_can_reject_early(monkeypatch):
    model = tiny().eval()
    outputs = [' À medição. ', ' À medição falhou.']
    stream = iter(zip(*([*ByteCodec.encode(value), ByteCodec.eos, *([ByteCodec.eos] * 20)] for value in outputs)))

    def forward(ids, caches, *, valid_tokens):
        choices = next(stream)
        scores = torch.full((*ids.shape, model.cfg.vocab), -torch.inf)
        for row, token in enumerate(choices):
            scores[row, -1, token] = 0.
        return scores, ()

    monkeypatch.setattr(model, 'forward_cached', forward)
    guard = exact_reply_prefix(['à medição.'])
    checked = model.generate_many(['ET', 'PPU'], 30, valid_utf8=True, prefix_ok=guard)
    assert checked == [outputs[0], ' À medição ']
    assert not guard(checked[1])


@pytest.mark.parametrize("change", ["hash", "role", "split", "empty", "duplicate_id", "outside", "unreviewed", "family_leak", "source_leak", "content_leak"])
def test_reject_invalid_datasets(dataset, tmp_path, change) -> None:
    path, root = dataset
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if change == "hash": rows[0]["source_sha256"] = "0" * 64
    elif change == "role": rows[0]["role"] = "wrong"
    elif change == "split": rows[0]["split"] = "wrong"
    elif change == "empty": rows[0]["target"] = ""
    elif change == "duplicate_id": rows[1]["id"] = rows[0]["id"]
    elif change == "outside":
        out = tmp_path / "outside.txt"; out.write_text("outside")
        rows[0]["source"] = "../outside.txt"
    elif change == "unreviewed": rows[0]["provenance"] = "self_generated"
    elif change == "family_leak": rows[-1]["family"] = rows[0]["family"]
    elif change == "source_leak":
        rows[-1]["source"] = rows[0]["source"]
        rows[-1]["source_sha256"] = rows[0]["source_sha256"]
    else:
        rows[-1]["prompt"], rows[-1]["target"] = rows[0]["prompt"], rows[0]["target"]
    path.write_text("\n".join(json.dumps(row) for row in rows))
    with pytest.raises(ValueError): read_examples(path, root, True)


def test_reject_symlink_escape(dataset, tmp_path) -> None:
    path, root = dataset
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    out = tmp_path / "outside.txt"; out.write_text("outside")
    link = root / "link.txt"; link.symlink_to(out)
    rows[0]["source"] = "link.txt"
    path.write_text(json.dumps(rows[0]))
    with pytest.raises(ValueError): read_examples(path, root, True)


def test_reviewed_examples_and_empty_data(dataset) -> None:
    path, root = dataset
    with pytest.raises(ValueError): read_examples(path, root)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows: row["provenance"] = "human_reviewed"
    path.write_text("\n".join(json.dumps(row) for row in rows))
    assert len(read_examples(path, root)) == len(rows)
    path.write_text("")
    with pytest.raises(ValueError): read_examples(path, root)


def test_missing_episode_and_invalid_hyperparameters(dataset) -> None:
    path, root = dataset
    ex = read_examples(path, root, True)
    with pytest.raises(ValueError): episodes([e for e in ex if e.role == "support"], "train")
    with pytest.raises(ValueError): evaluate(tiny(), [])
    with pytest.raises(ValueError): adapt(tiny(), ex[:1], 0, 0.1)
    with pytest.raises(ValueError): reptile_step(tiny(), [], meta_lr=0.1)
    with pytest.raises(ValueError): ModelConfig(width=0)
    with pytest.raises(ValueError): ModelConfig(width=31)
    with pytest.raises(ValueError): ModelConfig(context=0)


def test_nonfinite_checkpoint_and_export(tmp_path) -> None:
    model = tiny()
    with torch.no_grad(): next(model.parameters()).fill_(float("nan"))
    path = tmp_path / "bad.pt"; model.save(path, {})
    with pytest.raises(ValueError): NativeLM.load(path)
    with pytest.raises(ValueError): export_gguf(model, tmp_path / "bad.gguf")


def test_network_guard_blocks_connections_without_attempting_network() -> None:
    for event in ("socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto"):
        with pytest.raises(RuntimeError): deny_network(event, ())
    deny_network("open", ())
    # Em processo separado: não instala um hook permanente no runner de pytest.
    cmd = [sys.executable, "-c", "import sys,socket; from kuma_native.__main__ import deny_network; sys.addaudithook(deny_network); socket.getaddrinfo('example.com',443)"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    assert result.returncode != 0 and "rede desabilitada" in result.stderr


def test_cli_end_to_end(dataset, tmp_path) -> None:
    path, root = dataset
    output = tmp_path / "run"
    cmd = [sys.executable, "-m", "kuma_native", "train", "--dataset", str(path),
           "--source-root", str(root), "--output", str(output), "--iterations", "2",
           "--inner-steps", "1", "--allow-synthetic-test"]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    report = json.loads((output / "report.json").read_text())
    assert not report["production_ready"] and report["synthetic_examples"] == 16
    assert report["optimizer_steps"] == 4
    assert all(row["weight_delta_l2"] > 0 for row in report["history"])
    export = tmp_path / "export.gguf"
    subprocess.run([sys.executable, "-m", "kuma_native", "export", "--checkpoint",
                    str(output / "model.pt"), "--output", str(export)], check=True,
                   capture_output=True, timeout=30)
    assert export.read_bytes() == (output / "model.gguf").read_bytes()
    # Repetir não pode sobrescrever o checkpoint do experimento anterior.
    assert subprocess.run(cmd, capture_output=True, timeout=30).returncode != 0


def test_cli_supervised_baseline(dataset, tmp_path) -> None:
    path, root = dataset
    output = tmp_path / "baseline"
    subprocess.run([sys.executable, "-m", "kuma_native", "train", "--dataset", str(path),
                    "--source-root", str(root), "--output", str(output), "--iterations", "1",
                    "--method", "supervised", "--allow-synthetic-test"], check=True,
                   capture_output=True, timeout=60)
    assert json.loads((output / "report.json").read_text())["method"] == "supervised"


def test_kv_cache_equivalent_to_full_decoder():
    model = tiny().eval()
    ids = torch.tensor([[1, 34, 89, 45, 12, 9], [1, 5, 43, 9, 91, 20]])
    logits, caches = model.forward_cached(ids[:, :3])
    torch.testing.assert_close(logits, model(ids[:, :3]))
    for i in range(3, ids.shape[1]):
        logits, caches = model.forward_cached(ids[:, i:i+1], caches)
        torch.testing.assert_close(logits[:, -1], model(ids[:, :i+1])[:, -1], atol=1e-6, rtol=1e-4)
    assert model.generate('teste', 16) == model.generate('teste', 16, use_cache=False)


def test_single_request_cache_reuses_storage_and_matches_cached_decoder():
    model = tiny().eval()
    ids = torch.tensor([[1, 34, 89, 45, 12, 9]])
    logits, cache = model.forward_inference(ids[:, :3], capacity=ids.shape[1])
    expected, dynamic = model.forward_cached(ids[:, :3])
    torch.testing.assert_close(logits, expected[:, -1:], atol=1e-6, rtol=1e-4)
    buffers = [value.data_ptr() for block in cache.buffers for value in block]
    for position in range(3, ids.shape[1]):
        token = ids[:, position:position + 1]
        logits, cache = model.forward_inference(token, cache)
        expected, dynamic = model.forward_cached(token, dynamic)
        torch.testing.assert_close(logits, expected, atol=1e-6, rtol=1e-4)
        assert buffers == [value.data_ptr() for block in cache.buffers for value in block]
    with pytest.raises(ValueError, match='capacity'):
        model.forward_inference(ids[:, :1], cache)
    assert model.complete('Cláusula', 24, valid_utf8=True, preallocate_cache=True) == model.complete(
        'Cláusula', 24, valid_utf8=True
    )

"""Ensaio sintético reproduzível; não mede competência real em ET/PPU."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import torch
from kuma_native.__main__ import deny_network
from kuma_native.data import Example, read_examples
from kuma_native.model import ModelConfig, NativeLM
from kuma_native.retention import trajectory


def make_tasks(root: Path):
    root.mkdir(parents=True, exist_ok=False)
    records = []
    definitions = [
        ("A", [("finalidade", "objeto"), ("limites", "escopo")]),
        ("B", [("quantificar", "unidade"), ("comprovar", "evidencia")]),
        ("C", [("aprovar", "aceite"), ("nao pagar", "exclusao")]),
    ]
    for name, pairs in definitions:
        for role in ("support", "query"):
            for index, (question, target) in enumerate(pairs):
                id_ = f"{name}-{role}-{index}"
                source = root / (id_ + ".txt")
                source.write_text(f"TESTE SINTETICO {id_}: {question} -> {target}", encoding="utf-8")
                punctuation = "?" if role == "support" else " ?"
                records.append(Example(id_, name, name, "train", role, source.name,
                                       sha256(source.read_bytes()).hexdigest(),
                                       f"Tema {name}. Campo {question}{punctuation}\n", target,
                                       "synthetic_test", "engineering-fixture-not-domain-review"))
    dataset = root / "examples.jsonl"
    dataset.write_text("\n".join(json.dumps(asdict(e), ensure_ascii=False) for e in records), encoding="utf-8")
    examples = read_examples(dataset, root, True)
    return [(name, [e for e in examples if e.family == name and e.role == "support"],
             [e for e in examples if e.family == name and e.role == "query"])
            for name, _ in definitions], dataset


def run(output: Path, seeds: list[int], steps: int = 160, lr: float = 0.15, optimizer_name: str = "sgd") -> dict:
    if not seeds or len(seeds) != len(set(seeds)) or steps < 1:
        raise ValueError("Seeds únicas e passos positivos são obrigatórios")
    output.mkdir(parents=True, exist_ok=False)
    tasks, dataset = make_tasks(output / "sources")
    config = ModelConfig()
    runs = []
    started = time.monotonic()
    for seed in seeds:
        torch.manual_seed(seed)
        initial = NativeLM(config)
        for replay in (False, True):
            result = trajectory(initial, tasks, steps, lr, replay, optimizer_name)
            result["seed"] = seed
            runs.append(result)
            print(json.dumps({"seed": seed, "method": result["method"],
                              "accuracy": result["final_mean_accuracy"],
                              "forgetting": result["old_tasks_mean_forgetting"]}), flush=True)
    summaries = {}
    for method in ("sequential", "replay"):
        group = [r for r in runs if r["method"] == method]
        summaries[method] = {key: {"mean": statistics.mean(r[key] for r in group),
                                   "min": min(r[key] for r in group),
                                   "max": max(r[key] for r in group)}
                             for key in ("final_mean_accuracy", "old_tasks_mean_forgetting")}
    report = {"model": "KUMA", "benchmark": "synthetic_continual_learning_v1",
              "production_ready": False, "domain_competence_measured": False,
              "query_trained": False, "config": asdict(config), "seeds": seeds,
              "steps_per_stage": steps, "lr": lr, "device": "cpu",
              "optimizer": optimizer_name,
              "torch_version": str(torch.__version__), "task_order": [t[0] for t in tasks],
              "dataset_sha256": sha256(dataset.read_bytes()).hexdigest(),
              "elapsed_seconds": time.monotonic() - started, "summary": summaries, "runs": runs}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[23, 37, 53])
    parser.add_argument("--steps", type=int, default=160)
    parser.add_argument("--optimizer", choices=["sgd", "adamw"], default="sgd")
    parser.add_argument("--learning-rate", type=float)
    args = parser.parse_args()
    sys.addaudithook(deny_network)
    torch.set_num_threads(2)
    lr = args.learning_rate if args.learning_rate is not None else (0.001 if args.optimizer == "adamw" else 0.15)
    result = run(args.output, args.seeds, args.steps, lr, args.optimizer)
    print(json.dumps(result["summary"], indent=2))

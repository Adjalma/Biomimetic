"""CLI experimental sem APIs, sem leitura automática do Obsidian e sem fallback."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import sys
import time

import torch

from .data import episodes, read_examples
from .gguf_export import export_gguf
from .learning import adapt, evaluate, reptile_step, optimizer_for, supervised_step
from .model import ModelConfig, NativeLM
from .memory import snapshot, with_replay
from .selection import compare
from .vault import inventory
from .growth import evolve, GrowthPolicy


def deny_network(event: str, args: tuple) -> None:
    """Bloqueia sockets Python no processo de treino, inclusive fallback externo.

    Não é sandbox de código nativo: executar em rede isolada continua sendo
    necessário para auditar bibliotecas nativas ou o runtime legado inteiro.
    """
    if event in {"socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto"}:
        raise RuntimeError("KUMA: rede desabilitada neste processo de pesquisa")


def main() -> None:
    """Treina pesos novos ou exporta checkpoint próprio explicitamente indicado."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    train = sub.add_parser("train")
    train.add_argument("--dataset", type=Path, required=True)
    train.add_argument("--source-root", type=Path, required=True)
    train.add_argument("--replay-dataset", type=Path)
    train.add_argument("--replay-source-root", type=Path)
    train.add_argument("--resume", type=Path, help="Adapta checkpoint local sem sobrescrevê-lo")
    train.add_argument("--output", type=Path, required=True)
    train.add_argument("--iterations", type=int, default=50)
    train.add_argument("--inner-steps", type=int, default=3)
    train.add_argument("--seed", type=int, default=42)
    train.add_argument("--threads", type=int, default=2)
    train.add_argument("--context", type=int, default=256)
    train.add_argument("--width", type=int, default=64)
    train.add_argument("--layers", type=int, default=2)
    train.add_argument("--heads", type=int, default=4)
    train.add_argument("--hidden", type=int, default=192)
    train.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    train.add_argument("--allow-synthetic-test", action="store_true")
    train.add_argument("--method", choices=["reptile", "supervised", "supervised-adamw"], default="reptile")
    train.add_argument("--learning-rate", type=float)
    export = sub.add_parser("export")
    export.add_argument("--checkpoint", type=Path, required=True)
    export.add_argument("--output", type=Path, required=True)
    vault = sub.add_parser("inventory")
    vault.add_argument("--root", type=Path, required=True)
    vault.add_argument("--output", type=Path, required=True)
    generate = sub.add_parser("generate", help="Geração experimental com pesos locais")
    generate.add_argument("--checkpoint", type=Path, required=True)
    generate.add_argument("--prompt", required=True)
    generate.add_argument("--limit", type=int, default=32)
    selection = sub.add_parser("compare", help="Compara candidatos sem publicar pesos")
    selection.add_argument("--incumbent", type=Path, required=True)
    selection.add_argument("--candidate", type=Path, required=True)
    selection.add_argument("--dataset", type=Path, required=True)
    selection.add_argument("--source-root", type=Path, required=True)
    selection.add_argument("--output", type=Path, required=True)
    selection.add_argument("--allow-synthetic-test", action="store_true")
    selection.add_argument("--min-relative-gain", type=float, default=0.01)
    selection.add_argument("--max-family-regression", type=float, default=0.0)
    freeze = sub.add_parser("snapshot", help="Preserva fontes e exemplos localmente")
    freeze.add_argument("--dataset", type=Path, required=True)
    freeze.add_argument("--source-root", type=Path, required=True)
    freeze.add_argument("--output", type=Path, required=True)
    freeze.add_argument("--allow-synthetic-test", action="store_true")
    evolution = sub.add_parser("evolve", help="Experimento limitado de crescimento autônomo")
    evolution.add_argument("--checkpoint", type=Path, required=True)
    evolution.add_argument("--dataset", type=Path, required=True)
    evolution.add_argument("--source-root", type=Path, required=True)
    evolution.add_argument("--output", type=Path, required=True)
    evolution.add_argument("--rounds", type=int, default=4)
    evolution.add_argument("--steps-per-round", type=int, default=20)
    evolution.add_argument("--max-parameters", type=int, default=500_000)
    evolution.add_argument("--seed", type=int, default=42)
    evolution.add_argument("--allow-synthetic-test", action="store_true")
    args = parser.parse_args()
    sys.addaudithook(deny_network)
    if args.command == "evolve":
        torch.set_num_threads(2)
        torch.manual_seed(args.seed)
        model, _ = NativeLM.load(args.checkpoint)
        examples = read_examples(args.dataset, args.source_root, args.allow_synthetic_test)
        report = evolve(model, examples, args.output, GrowthPolicy(max_parameters=args.max_parameters),
                        args.rounds, args.steps_per_round)
        report.update(seed=args.seed, dataset_sha256=sha256(args.dataset.read_bytes()).hexdigest(),
                      parent_checkpoint_sha256=sha256(args.checkpoint.read_bytes()).hexdigest())
        (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return
    if args.command == "snapshot":
        print(json.dumps(snapshot(args.dataset, args.source_root, args.output,
                                  args.allow_synthetic_test), ensure_ascii=False))
        return
    if args.command == "generate":
        torch.set_num_threads(2)
        model, _ = NativeLM.load(args.checkpoint)
        print(json.dumps({"model": "KUMA", "production_ready": False,
                          "text": model.generate(args.prompt, args.limit)}, ensure_ascii=False))
        return
    if args.command == "compare":
        torch.set_num_threads(2)
        incumbent, _ = NativeLM.load(args.incumbent)
        candidate, _ = NativeLM.load(args.candidate)
        examples = read_examples(args.dataset, args.source_root, args.allow_synthetic_test)
        report = compare(incumbent, candidate, examples, args.min_relative_gain,
                         args.max_family_regression)
        report.update(dataset_sha256=sha256(args.dataset.read_bytes()).hexdigest(),
                      incumbent_sha256=sha256(args.incumbent.read_bytes()).hexdigest(),
                      candidate_sha256=sha256(args.candidate.read_bytes()).hexdigest())
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(report, out, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False))
        return
    if args.command == "inventory":
        report = inventory(args.root)
        # Saída nova: não sobrescreve uma nota, nem um manifesto anterior.
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(report, out, ensure_ascii=False, indent=2)
        print(json.dumps({"file_count": report["file_count"], "training_performed": False}))
        return
    if args.command == "export":
        model, _ = NativeLM.load(args.checkpoint)
        export_gguf(model, args.output)
        print(json.dumps({"file": str(args.output), "production_ready": False}))
        return
    if args.iterations < 1 or args.inner_steps < 1 or args.threads < 1:
        parser.error("iterations, inner-steps e threads devem ser positivos")
    if bool(args.replay_dataset) != bool(args.replay_source_root):
        parser.error("Replay exige dataset e source-root juntos")
    lr = args.learning_rate if args.learning_rate is not None else (0.001 if args.method == "supervised-adamw" else 0.1)
    if not math.isfinite(lr) or lr <= 0:
        parser.error("learning-rate deve ser finita e positiva")
    # Não sobrescreve uma execução anterior nem publica novos pesos no GPS.
    args.output.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    random.seed(args.seed)
    examples = read_examples(args.dataset, args.source_root, args.allow_synthetic_test)
    replay_count = 0
    if args.replay_dataset:
        memory = read_examples(args.replay_dataset, args.replay_source_root, args.allow_synthetic_test)
        examples = with_replay(examples, memory)
        replay_count = len(memory)
    tasks = episodes(examples, "train")
    validation = episodes(examples, "validation")
    test = episodes(examples, "test")
    device = "cuda" if args.device == "auto" and torch.cuda.is_available() else args.device
    if device == "auto":
        device = "cpu"
    if device == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA solicitada, mas indisponível; nenhuma substituição silenciosa")
    if args.resume:
        model, _ = NativeLM.load(args.resume)
        model = model.to(device)
    else:
        model = NativeLM(ModelConfig(width=args.width, layers=args.layers, heads=args.heads,
                                    hidden=args.hidden, context=args.context)).to(device)
    initial = evaluate(model, validation, args.inner_steps)
    start = time.monotonic()
    history = []
    optimizer = optimizer_for(model, "adamw", lr) if args.method == "supervised-adamw" else None
    for iteration in range(args.iterations):
        if args.method == "reptile":
            metrics = reptile_step(model, tasks, args.inner_steps, inner_lr=lr)
        elif optimizer is not None:
            last_loss = 0.0
            for support, _ in tasks:
                for _ in range(args.inner_steps):
                    last_loss = supervised_step(model, support, optimizer)
            metrics = {"algorithm": "supervised-adamw", "tasks": len(tasks), "last_loss": last_loss}
        else:
            # Baseline tem o mesmo número de passos internos por iteração.
            for support, _ in tasks:
                candidate = adapt(model, support, args.inner_steps, lr)
                model.load_state_dict(candidate.state_dict())
            metrics = {"algorithm": "supervised", "tasks": len(tasks)}
        history.append({"iteration": iteration + 1, **metrics})
    report = {"stage": "experimental_not_contract_generator", "production_ready": False,
              "pretrained_weights": False, "network": "python_socket_audit_guard",
              "method": args.method, "seed": args.seed, "config": asdict(model.cfg),
              "learning_rate": lr,
              "device": device, "torch_version": str(torch.__version__),
              "parameters": sum(p.numel() for p in model.parameters()),
              "dataset_sha256": sha256(args.dataset.read_bytes()).hexdigest(),
              "parent_checkpoint_sha256": sha256(args.resume.read_bytes()).hexdigest() if args.resume else None,
              "replay_dataset_sha256": sha256(args.replay_dataset.read_bytes()).hexdigest() if args.replay_dataset else None,
              "replay_examples": replay_count,
              "synthetic_examples": sum(e.provenance == "synthetic_test" for e in examples),
              "source_hashes": sorted({e.source_sha256 for e in examples}),
              "validation_initial": initial,
              "validation_final": evaluate(model, validation, args.inner_steps),
              "test_final": evaluate(model, test, args.inner_steps),
              "iterations": args.iterations, "inner_steps": args.inner_steps,
              "optimizer_steps": args.iterations * args.inner_steps * len(tasks),
              "elapsed_seconds": time.monotonic() - start, "history": history}
    model.save(args.output / "model.pt", {"dataset_sha256": report["dataset_sha256"],
                                         "method": args.method, "seed": args.seed,
                                         "parent_checkpoint_sha256": report["parent_checkpoint_sha256"],
                                         "replay_dataset_sha256": report["replay_dataset_sha256"]})
    export_gguf(model, args.output / "model.gguf")
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in {"history", "source_hashes"}}, indent=2))


if __name__ == "__main__":
    main()

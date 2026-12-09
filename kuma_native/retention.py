"""Ensaio longitudinal de retenção; usa query sem adaptá-la ou treiná-la."""

import copy
import math

import torch

from .data import Example
from .learning import loss, optimizer_for, supervised_step
from .model import ByteCodec, NativeLM


def measure(model: NativeLM, query: list[Example]) -> dict:
    """Perda e correspondência exata de geração livre, sem teacher forcing na saída."""
    was_training = model.training
    try:
        model.eval()
        with torch.no_grad():
            value = float(loss(model, query))
        predictions = []
        for example in query:
            # Orçamento fixado por contexto, independente do tamanho da resposta correta.
            limit = min(32, model.cfg.context - len(ByteCodec.encode(example.prompt)) - 1)
            if limit < 1:
                raise ValueError("Sem contexto para avaliar geração")
            text = model.generate(example.prompt, limit)
            predictions.append({"id": example.id, "expected": example.target,
                                "generated": text, "exact_match": text == example.target})
        return {"query_loss": value, "exact_match": sum(p["exact_match"] for p in predictions) / len(predictions),
                "examples": len(predictions), "predictions": predictions}
    finally:
        model.train(was_training)


def train_stage(model: NativeLM, support: list[Example],
                memory: list[list[Example]], steps: int, lr: float,
                optimizer_name: str = "sgd") -> tuple[NativeLM, dict]:
    """Treina candidato; alterna novo/antigo quando replay está habilitado.

    Reusa a otimização real do núcleo. Número de passos é igual com e sem
    replay; os exemplos novos recebem menos passos quando há memória.
    """
    if steps < 1 or not math.isfinite(lr) or lr <= 0 or not support:
        raise ValueError("Passos, taxa e exemplos devem ser válidos")
    if any(not group for group in memory):
        raise ValueError("Episódio vazio na memória")
    if any(e.split != "train" or e.role != "support" for group in [support, *memory] for e in group):
        raise ValueError("Somente support de treino pode alterar pesos")
    candidate = copy.deepcopy(model)
    optimizer = optimizer_for(candidate, optimizer_name, lr)
    counts = {"new_steps": 0, "replay_steps": 0, "target_tokens_seen": 0}
    for step in range(steps):
        replay = bool(memory) and step % 2 == 1
        batch = memory[(step // 2) % len(memory)] if replay else support
        supervised_step(candidate, batch, optimizer)
        counts["replay_steps" if replay else "new_steps"] += 1
        counts["target_tokens_seen"] += sum(len(ByteCodec.encode(e.target)) + 1 for e in batch)
    return candidate, counts


def trajectory(initial: NativeLM, tasks: list[tuple[str, list[Example], list[Example]]],
               steps: int, lr: float, replay: bool, optimizer_name: str = "sgd") -> dict:
    if len(tasks) < 2:
        raise ValueError("Retenção requer pelo menos duas tarefas sucessivas")
    model = copy.deepcopy(initial)
    memory, stages = [], []
    for index, (name, support, _query) in enumerate(tasks):
        model, counts = train_stage(model, support, memory if replay else [], steps, lr, optimizer_name)
        scores = {label: measure(model, query) for label, _, query in tasks[:index + 1]}
        stages.append({"learned_task": name, "optimizer_steps": steps, **counts, "scores": scores})
        memory.append(support)
    final = stages[-1]["scores"]
    forgetting = {}
    for name, _, _ in tasks[:-1]:
        best = max(s["scores"][name]["exact_match"] for s in stages if name in s["scores"])
        forgetting[name] = best - final[name]["exact_match"]
    return {"method": "replay" if replay else "sequential", "stages": stages,
            "optimizer": optimizer_name,
            "final_mean_accuracy": sum(v["exact_match"] for v in final.values()) / len(final),
            "old_tasks_mean_forgetting": sum(forgetting.values()) / len(forgetting),
            "forgetting_by_task": forgetting,
            "production_ready": False}

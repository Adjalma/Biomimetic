"""Atualização real de pesos: SGD interno e Reptile externo.

As analogias biomiméticas se limitam à plasticidade rápida e consolidação lenta;
não representam simulação de um cérebro. Métricas são perdas observadas.
"""

import copy
import math
import torch
from torch.nn import functional as F

from .data import Example, batch
from .model import NativeLM


def loss(model: NativeLM, examples: list[Example]) -> torch.Tensor:
    """Entropia cruzada dos tokens-alvo dos exemplos fornecidos."""
    x, y = batch(examples, model.cfg.context, next(model.parameters()).device)
    value = F.cross_entropy(model(x).flatten(0, 1), y.flatten(), ignore_index=-100)
    if not torch.isfinite(value):
        raise ValueError("Perda não finita")
    return value


def adapt(model: NativeLM, support: list[Example], steps: int, lr: float) -> NativeLM:
    """Adapta clone; a memória de longo prazo não muda durante a avaliação."""
    if steps < 1 or not math.isfinite(lr) or lr <= 0:
        raise ValueError("Passos e taxa de aprendizado devem ser positivos")
    candidate = copy.deepcopy(model).train()
    optimizer = torch.optim.SGD(candidate.parameters(), lr=lr)
    for _ in range(steps):
        optimizer.zero_grad(set_to_none=True)
        loss(candidate, support).backward()
        torch.nn.utils.clip_grad_norm_(candidate.parameters(), 1.0, error_if_nonfinite=True)
        optimizer.step()
    return candidate


def optimizer_for(model: NativeLM, name: str, lr: float) -> torch.optim.Optimizer:
    """Otimizador explícito; AdamW mantém momentos durante a sequência de treino."""
    if not math.isfinite(lr) or lr <= 0:
        raise ValueError("Taxa de aprendizado deve ser finita e positiva")
    if name == "sgd":
        return torch.optim.SGD(model.parameters(), lr=lr)
    if name == "adamw":
        return torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    raise ValueError("Otimizador não suportado")


def supervised_step(model: NativeLM, support: list[Example], optimizer: torch.optim.Optimizer) -> float:
    """Atualiza somente support de treino; query não pode alimentar otimização."""
    if not support or any(e.split != "train" or e.role != "support" for e in support):
        raise ValueError("Atualização supervisionada exige support de treino")
    model.train()
    optimizer.zero_grad(set_to_none=True)
    value = loss(model, support)
    value.backward()
    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=True)
    optimizer.step()
    return float(value.detach())


def evaluate(model: NativeLM, tasks: list[tuple[list[Example], list[Example]]],
             steps: int = 3, lr: float = 0.1) -> dict:
    """Avalia query antes/depois de adaptação apenas no support."""
    if not tasks:
        raise ValueError("Sem tarefas para avaliação")
    before, after = [], []
    was_training = model.training
    try:
        model.eval()
        for support, query in tasks:
            with torch.no_grad():
                before.append(float(loss(model, query)))
            candidate = adapt(model, support, steps, lr).eval()
            with torch.no_grad():
                after.append(float(loss(candidate, query)))
    finally:
        model.train(was_training)
    return {"query_loss_before": sum(before) / len(before),
            "query_loss_after": sum(after) / len(after), "tasks": len(tasks)}


def reptile_step(model: NativeLM, tasks: list[tuple[list[Example], list[Example]]],
                 steps: int = 3, inner_lr: float = 0.1, meta_lr: float = 0.25) -> dict:
    """Todos os clones partem da mesma inicialização; média dos deslocamentos.

    Query não entra no gradiente. Em Reptile, a atualização externa usa pesos
    adaptados no support; query é avaliação independente.
    """
    if not tasks or not math.isfinite(meta_lr) or not 0 < meta_lr <= 1:
        raise ValueError("Tarefas vazias ou meta_lr fora de (0,1]")
    deltas = [torch.zeros_like(p) for p in model.parameters()]
    for support, _query in tasks:
        candidate = adapt(model, support, steps, inner_lr)
        with torch.no_grad():
            for delta, base, fast in zip(deltas, model.parameters(), candidate.parameters()):
                delta.add_((fast - base) / len(tasks))
    with torch.no_grad():
        for base, delta in zip(model.parameters(), deltas):
            if not torch.isfinite(delta).all():
                raise ValueError("Atualização não finita")
        for base, delta in zip(model.parameters(), deltas):
            base.add_(delta, alpha=meta_lr)
    return {"algorithm": "reptile", "tasks": len(tasks),
            "weight_delta_l2": math.sqrt(sum(float(d.square().sum()) for d in deltas)) * meta_lr}

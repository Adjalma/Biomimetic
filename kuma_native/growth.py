"""Expansão limitada de FFN preservando a função inicial e avaliação independente."""

import copy
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import math
from pathlib import Path

import torch

from .data import Example, episodes, validate_partition
from .learning import evaluate
from .model import NativeLM
from .retention import train_stage
from .selection import compare


@dataclass(frozen=True)
class GrowthPolicy:
    window: int = 3
    plateau_tolerance: float = 0.01
    minimum_loss: float = 0.05
    extra_hidden: int = 64
    max_parameters: int = 500_000
    max_attempts: int = 1

    def __post_init__(self):
        if (self.window < 2 or self.extra_hidden < 1 or self.max_parameters < 1
                or not 0 <= self.max_attempts <= 3
                or not math.isfinite(self.plateau_tolerance)
                or not 0 <= self.plateau_tolerance < 1
                or not math.isfinite(self.minimum_loss) or self.minimum_loss < 0):
            raise ValueError("Política de crescimento inválida")


def parameter_count(model: NativeLM) -> int:
    return sum(p.numel() for p in model.parameters())


def proposed_parameters(model: NativeLM, extra_hidden: int) -> int:
    return parameter_count(model) + 3 * model.cfg.width * model.cfg.layers * extra_hidden


def expand(model: NativeLM, extra_hidden: int, max_parameters: int) -> NativeLM:
    """Acrescenta neurônios FFN; saída dos novos neurônios começa com peso zero.

    Não altera largura de atenção, tokenizer, contexto ou pesos antigos. Pode
    haver diferença de arredondamento numérico de GEMM; não se promete igualdade
    bit a bit. A ampliação inicialmente não adiciona conhecimento.
    """
    if extra_hidden < 1 or proposed_parameters(model, extra_hidden) > max_parameters:
        raise ValueError("Expansão excede orçamento ou tamanho inválido")
    cfg = replace(model.cfg, hidden=model.cfg.hidden + extra_hidden)
    ref = next(model.parameters())
    candidate = NativeLM(cfg).to(device=ref.device, dtype=ref.dtype)
    target = candidate.state_dict()
    with torch.no_grad():
        for name, value in model.state_dict().items():
            if name.endswith(("gate.weight", "up.weight")):
                target[name][:model.cfg.hidden].copy_(value)
            elif name.endswith("down.weight"):
                target[name].zero_()
                target[name][:, :model.cfg.hidden].copy_(value)
            else:
                target[name].copy_(value)
    candidate.train(model.training)
    return candidate


def growth_reason(model: NativeLM, history: list[float], attempts: int,
                  policy: GrowthPolicy) -> str:
    if any(not math.isfinite(v) or v < 0 for v in history):
        raise ValueError("Histórico de perda inválido")
    if attempts >= policy.max_attempts:
        return "attempt_budget_exhausted"
    if proposed_parameters(model, policy.extra_hidden) > policy.max_parameters:
        return "parameter_budget_exceeded"
    if len(history) < policy.window:
        return "insufficient_history"
    recent = history[-policy.window:]
    if recent[-1] <= policy.minimum_loss:
        return "loss_already_below_threshold"
    improvement = (recent[0] - recent[-1]) / max(recent[0], 1e-12)
    if improvement > policy.plateau_tolerance:
        return "still_learning"
    return "plateau_candidate"


def evolve(initial: NativeLM, examples: list[Example], output: Path,
           policy: GrowthPolicy = GrowthPolicy(), rounds: int = 4,
           steps_per_round: int = 20, lr: float = 0.001) -> dict:
    """Decide experimentar expansão e seleciona candidato apenas neste laboratório.

    Não lê teste final, não altera pai/GPS e nunca declara prontidão de produção.
    Limiares heurísticos detectam estagnação, não diagnosticam falta de capacidade.
    """
    if not 1 <= rounds <= 20 or not 1 <= steps_per_round <= 200 or not math.isfinite(lr) or lr <= 0:
        raise ValueError("Orçamento deve ser limitado: 1–20 rodadas, 1–200 passos")
    validate_partition(examples)
    tasks = episodes(examples, "train")
    validation = episodes(examples, "validation")
    support = [e for s, _ in tasks for e in s]
    output.mkdir(parents=True, exist_ok=False)
    current = copy.deepcopy(initial)
    history = [evaluate(current, validation)["query_loss_before"]]
    attempts, records = 0, []
    current.save(output / "initial.pt", {"role": "research_incumbent"})
    initial_hash = sha256((output / "initial.pt").read_bytes()).hexdigest()
    for index in range(rounds):
        baseline, _ = train_stage(current, support, [], steps_per_round, lr, "adamw")
        baseline_decision = compare(current, baseline, examples)
        if baseline_decision["eligible_for_research"]:
            current = baseline
        history.append(evaluate(current, validation)["query_loss_before"])
        reason = growth_reason(current, history, attempts, policy)
        row = {"round": index + 1, "baseline_decision": baseline_decision,
               "growth_reason": reason, "growth_attempted": False, "growth_accepted": False}
        if reason == "plateau_candidate":
            attempts += 1
            # Controle com a mesma quantidade adicional de treino: crescer só
            # merece crédito se superar continuar treinando a rede menor.
            control, _ = train_stage(current, support, [], steps_per_round, lr, "adamw")
            larger = expand(current, policy.extra_hidden, policy.max_parameters)
            larger, _ = train_stage(larger, support, [], steps_per_round, lr, "adamw")
            decision = compare(current, larger, examples, allow_structural_growth=True)
            structural_decision = compare(control, larger, examples, allow_structural_growth=True)
            control_decision = compare(current, control, examples)
            accepted = decision["eligible_for_research"] and structural_decision["eligible_for_research"]
            row.update(growth_attempted=True, growth_decision=decision,
                       structural_control_decision=structural_decision, control_decision=control_decision,
                       proposed_parameters=parameter_count(larger))
            larger.save(output / f"growth-{attempts}.pt", {"accepted": accepted,
                                                          "initial_checkpoint_sha256": initial_hash})
            if control_decision["eligible_for_research"]:
                current = control
            if accepted:
                current = larger
                history = [evaluate(current, validation)["query_loss_before"]]
                row["growth_accepted"] = True
        row["selected_parameters"] = parameter_count(current)
        records.append(row)
    current.save(output / "selected.pt", {"initial_checkpoint_sha256": initial_hash,
                                           "role": "research_selection_only"})
    report = {"model": "KUMA", "production_ready": False, "gps_modified": False,
              "test_used_for_selection": False, "policy": asdict(policy), "rounds": records,
              "steps_per_round": steps_per_round, "lr": lr,
              "initial_parameters": parameter_count(initial), "selected_parameters": parameter_count(current),
              "growth_attempts": attempts, "initial_checkpoint_sha256": initial_hash,
              "sources_sha256": sorted({e.source_sha256 for e in examples if e.split != "test"})}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report

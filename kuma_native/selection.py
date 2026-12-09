"""Seleção experimental por evidência, sem publicar pesos ou alterar o GPS."""

import math

from .data import Example, episodes
from .learning import evaluate
from .model import NativeLM


def compare(incumbent: NativeLM, candidate: NativeLM, examples: list[Example],
            min_relative_gain: float = 0.01, max_family_regression: float = 0.0,
            adaptation_steps: int = 3, allow_structural_growth: bool = False) -> dict:
    """Compara somente validação, mantendo teste final fora da seleção.

    Perda de tokens é uma medida de engenharia, não de correção contratual.
    Todas as famílias de validação participam da barreira de regressão.
    Não altera nenhum modelo, arquivo ativo ou declaração de prontidão.
    """
    if (not math.isfinite(min_relative_gain) or not 0 < min_relative_gain < 1
            or not math.isfinite(max_family_regression)
            or not 0 <= max_family_regression < 1):
        raise ValueError("Ganho deve estar em (0,1); tolerância em [0,1)")
    if incumbent.cfg != candidate.cfg and not allow_structural_growth:
        raise ValueError("Esta comparação requer configurações idênticas")
    if (incumbent.cfg.vocab, incumbent.cfg.context) != (candidate.cfg.vocab, candidate.cfg.context):
        raise ValueError("Crescimento não pode alterar vocabulário ou contexto da avaliação")
    validation = [e for e in examples if e.split == "validation"]
    families = sorted({e.family for e in validation})
    if not families:
        raise ValueError("Validação independente obrigatória para seleção")
    records = []
    for family in families:
        tasks = episodes([e for e in validation if e.family == family], "validation")
        before = evaluate(incumbent, tasks, adaptation_steps)
        after = evaluate(candidate, tasks, adaptation_steps)
        regressions = [name for name in ("query_loss_before", "query_loss_after")
                       if after[name] > before[name] * (1 + max_family_regression)]
        records.append({"family": family, "incumbent": before, "candidate": after,
                        "regressed_metrics": regressions})
    base_loss = sum(r["incumbent"]["query_loss_after"] for r in records) / len(records)
    new_loss = sum(r["candidate"]["query_loss_after"] for r in records) / len(records)
    relative_gain = (base_loss - new_loss) / max(base_loss, 1e-12)
    reasons = []
    if relative_gain < min_relative_gain:
        reasons.append("insufficient_validation_gain")
    if any(r["regressed_metrics"] for r in records):
        reasons.append("family_regression")
    return {"stage": "research_selection_only", "production_ready": False,
            "model_updated": False, "test_used_for_selection": False,
            "structural_comparison": incumbent.cfg != candidate.cfg,
            "eligible_for_research": not reasons, "reasons": reasons,
            "relative_gain": relative_gain, "min_relative_gain": min_relative_gain,
            "max_family_regression": max_family_regression,
            "adaptation_steps": adaptation_steps, "families": records}

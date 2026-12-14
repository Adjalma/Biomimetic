"""Opt-in residual FFN for experimental technical replies."""
from contextlib import contextmanager
from contextvars import ContextVar

import torch
from torch import nn
from torch.nn import functional as F


class ProcedureExpert(nn.Module):
    """An extra path after the final Transformer block and before its output norm."""

    def __init__(self, norm, width, rank, *, gated):
        super().__init__()
        if rank < 2 or rank % 2:
            raise ValueError('Rank must be positive and even for a matched comparison')
        hidden = rank if gated else 3 * rank // 2
        self.norm = norm.requires_grad_(False)
        self.gated = gated
        self.project_in = nn.Linear(width, 2 * hidden if gated else hidden, bias=False)
        self.project_out = nn.Linear(hidden, width, bias=False)
        nn.init.zeros_(self.project_out.weight)
        self._active = ContextVar('kuma_procedure_expert', default=False)

    @contextmanager
    def activate(self):
        token = self._active.set(True)
        try:
            yield
        finally:
            self._active.reset(token)

    def procedure_features(self, hidden):
        projected = self.project_in(hidden)
        if self.gated:
            gate, value = projected.chunk(2, dim=-1)
            projected = F.silu(gate) * value
        return self.norm(hidden + self.project_out(projected))

    def forward(self, hidden):
        if self._active.get():
            return self.procedure_features(hidden)
        return self.norm(hidden)

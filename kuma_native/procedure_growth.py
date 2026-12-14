"""Localized structural growth of an existing conditioned procedure writer."""
from contextlib import contextmanager
from contextvars import ContextVar

import torch
from torch import nn
from torch.nn import functional as F


class ProcedureGrowth(nn.Module):
    def __init__(self, parent, width, branch_width, actions):
        super().__init__()
        if branch_width < 1 or not actions:
            raise ValueError('Growth requires a positive width and at least one action')
        self.parent = parent.requires_grad_(False)
        self.actions = frozenset(actions)
        self.project_in = nn.Linear(width, 2*branch_width, bias=False)
        self.project_out = nn.Linear(branch_width, width, bias=False)
        nn.init.zeros_(self.project_out.weight)
        self._action = ContextVar('kuma_grown_procedure', default=None)

    @contextmanager
    def activate(self, action):
        token = self._action.set(action)
        try:
            yield
        finally:
            self._action.reset(token)

    def features(self, hidden, action):
        value = self.parent.features(hidden, action)
        if action in self.actions:
            gate, multiplier = self.project_in(value).chunk(2, dim=-1)
            value = value + self.project_out(F.silu(gate) * multiplier)
        return value

    def forward(self, hidden):
        action = self._action.get()
        return self.parent(hidden) if action is None else self.features(hidden, action)

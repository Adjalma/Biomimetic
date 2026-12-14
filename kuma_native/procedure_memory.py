"""Late residual attention over two verified, item-linked procedure actions."""
from contextlib import contextmanager
from contextvars import ContextVar
from math import sqrt

import torch
from torch import nn


class ProcedureMemory(nn.Module):
    def __init__(self, norm, width, rank, action_count, *, attention):
        super().__init__()
        self.norm = norm.requires_grad_(False)
        self.attention = attention
        self.actions = nn.Embedding(action_count, rank)
        self.slots = nn.Embedding(2, rank)
        self.query = nn.Linear(width, rank, bias=False)
        self.key = nn.Linear(rank, rank, bias=False)
        self.value = nn.Linear(rank, rank, bias=False)
        self.out = nn.Linear(rank, width, bias=False)
        nn.init.zeros_(self.out.weight)
        self._plans = ContextVar('kuma_procedure_memory', default=None)

    @contextmanager
    def activate(self, plans):
        if len(plans) != 2 or any(not 0 <= group < self.actions.num_embeddings for group in plans):
            raise ValueError('Two supported procedure actions are required')
        token = self._plans.set(tuple(plans))
        try:
            yield
        finally:
            self._plans.reset(token)

    def features(self, hidden, plans):
        ids = torch.as_tensor(plans, device=hidden.device, dtype=torch.long)
        memory = self.actions(ids) * (1 + self.slots.weight)
        key, value = self.key(memory), self.value(memory)
        scores = self.query(hidden) @ key.T / sqrt(self.key.out_features)
        if self.attention:
            signal = scores.softmax(-1) @ value
        else:
            signal = scores.mean(-1, keepdim=True).sigmoid() * value.mean(0)
        return self.norm(hidden + self.out(signal))

    def forward(self, hidden):
        plans = self._plans.get()
        return self.norm(hidden) if plans is None else self.features(hidden, plans)

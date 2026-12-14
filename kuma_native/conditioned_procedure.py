"""Internal residual writers with explicit, request-local procedure conditioning."""
from contextlib import contextmanager
from contextvars import ContextVar

import torch
from torch import nn
from torch.nn import functional as F


class ConditionedProcedure(nn.Module):
    def __init__(self, norm, width, rank, routes):
        super().__init__()
        count = max(routes) + 1
        if rank % count or min(routes) != 0:
            raise ValueError('Rank must be shared equally across the experts')
        self.norm = norm.requires_grad_(False)
        self.routes = tuple(routes)
        hidden = rank // count
        self.condition = nn.Embedding(len(routes), width)
        self.inputs = nn.ModuleList(nn.Linear(width, 2 * hidden, bias=False) for _ in range(count))
        self.outputs = nn.ModuleList(nn.Linear(hidden, width, bias=False) for _ in range(count))
        for layer in self.outputs:
            nn.init.zeros_(layer.weight)
        self._action = ContextVar('kuma_conditioned_action', default=None)

    @contextmanager
    def activate(self, action):
        if not 0 <= action < len(self.routes):
            raise ValueError('Unsupported procedure action')
        token = self._action.set(action)
        try:
            yield
        finally:
            self._action.reset(token)

    @contextmanager
    def activate_batch(self, actions):
        actions = tuple(actions)
        if not actions or any(not 0 <= action < len(self.routes) for action in actions):
            raise ValueError('Unsupported batched procedure actions')
        token = self._action.set(actions)
        try:
            yield
        finally:
            self._action.reset(token)

    def features(self, hidden, action):
        route = self.routes[action]
        conditioned = hidden + self.condition.weight[action]
        gate, value = self.inputs[route](conditioned).chunk(2, dim=-1)
        return self.norm(hidden + self.outputs[route](F.silu(gate) * value))

    def forward(self, hidden):
        action = self._action.get()
        if action is None:
            return self.norm(hidden)
        if not isinstance(action, tuple):
            return self.features(hidden, action)
        if hidden.ndim != 3 or hidden.shape[0] != len(action):
            raise ValueError('One action is required for every prompt in the batch')
        output = torch.empty_like(hidden)
        for group in dict.fromkeys(action):
            rows = [index for index, selection in enumerate(action) if selection == group]
            output[rows] = self.features(hidden[rows], group)
        return output

"""A trainable residual for clause routing with an immutable reference selector."""
import torch
from torch import nn
from torch.nn import functional as F


class ClauseCorrection(nn.Module):
    def __init__(self, parent, width):
        super().__init__()
        self.parent = parent.requires_grad_(False)
        self.project = nn.Linear(parent.in_features, width, bias=False)
        self.out = nn.Linear(width, parent.out_features, bias=False)
        nn.init.zeros_(self.out.weight)

    def forward(self, vectors):
        return self.parent(vectors) + self.out(F.gelu(self.project(vectors)))

    @torch.no_grad()
    def inherit(self, previous):
        channel_strength = previous.out.weight.square().sum(0)
        keep = min(len(channel_strength), self.project.out_features)
        channels = channel_strength.argsort(descending=True)[:keep]
        self.project.weight[:keep].copy_(previous.project.weight[channels])
        self.out.weight[:, :keep].copy_(previous.out.weight[:, channels])

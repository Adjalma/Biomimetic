"""Decoder causal pequeno, inicializado aleatoriamente, sem pesos pré-treinados.

Usa operações PyTorch e arquitetura conhecida (RMSNorm, RoPE, SwiGLU).
Não reivindica uma nova descoberta de arquitetura ou inteligência biológica.
"""

from dataclasses import asdict, dataclass
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F


@dataclass(frozen=True)
class ModelConfig:
    width: int = 64
    layers: int = 2
    heads: int = 4
    hidden: int = 192
    context: int = 256
    vocab: int = 259

    def __post_init__(self) -> None:
        if min(self.width, self.layers, self.heads, self.hidden) < 1:
            raise ValueError("Dimensões devem ser positivas")
        if self.width % self.heads or (self.width // self.heads) % 2:
            raise ValueError("Dimensão de cabeça deve ser par e dividir width")
        if self.vocab != 259 or not 8 <= self.context <= 8192:
            raise ValueError("Vocabulário byte fixo; contexto entre 8 e 8192")


class ByteCodec:
    """UTF-8 sem vocabulário aprendido de terceiros; 3 tokens especiais."""

    bos, eos, pad = 1, 2, 0

    @staticmethod
    def encode(text: str) -> list[int]:
        return [value + 3 for value in text.encode("utf-8")]

    @staticmethod
    def decode(ids: list[int]) -> str:
        return bytes(value - 3 for value in ids if 3 <= value < 259).decode(
            "utf-8", errors="replace"
        )


class RMSNorm(nn.Module):
    def __init__(self, width: int) -> None:
        super().__init__()
        self.weight = nn.Parameter(torch.ones(width))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x * torch.rsqrt(x.float().square().mean(-1, keepdim=True) + 1e-5) * self.weight


def rotary(x: torch.Tensor) -> torch.Tensor:
    """RoPE em pares adjacentes, base 10000, sem estado treinável."""
    d = x.shape[-1]
    inv = 10000.0 ** (-torch.arange(0, d, 2, device=x.device).float() / d)
    phase = torch.arange(x.shape[-2], device=x.device).float()[:, None] * inv
    a, b = x[..., 0::2], x[..., 1::2]
    return torch.stack((a * phase.cos() - b * phase.sin(),
                        a * phase.sin() + b * phase.cos()), dim=-1).flatten(-2).to(x.dtype)


class Block(nn.Module):
    def __init__(self, cfg: ModelConfig) -> None:
        super().__init__()
        self.heads = cfg.heads
        self.attn_norm = RMSNorm(cfg.width)
        self.ffn_norm = RMSNorm(cfg.width)
        self.q = nn.Linear(cfg.width, cfg.width, bias=False)
        self.k = nn.Linear(cfg.width, cfg.width, bias=False)
        self.v = nn.Linear(cfg.width, cfg.width, bias=False)
        self.o = nn.Linear(cfg.width, cfg.width, bias=False)
        self.gate = nn.Linear(cfg.width, cfg.hidden, bias=False)
        self.up = nn.Linear(cfg.width, cfg.hidden, bias=False)
        self.down = nn.Linear(cfg.hidden, cfg.width, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, t, d = x.shape
        z = self.attn_norm(x)
        def heads(layer: nn.Module) -> torch.Tensor:
            return layer(z).view(b, t, self.heads, d // self.heads).transpose(1, 2)
        attention = F.scaled_dot_product_attention(
            rotary(heads(self.q)), rotary(heads(self.k)), heads(self.v), is_causal=True
        )
        x = x + self.o(attention.transpose(1, 2).contiguous().view(b, t, d))
        z = self.ffn_norm(x)
        return x + self.down(F.silu(self.gate(z)) * self.up(z))


class NativeLM(nn.Module):
    """Modelo de pesquisa; não está habilitado como gerador contratual do GPS."""

    def __init__(self, cfg: ModelConfig = ModelConfig()) -> None:
        super().__init__()
        self.cfg = cfg
        self.gradient_checkpointing = False
        self.embedding = nn.Embedding(cfg.vocab, cfg.width)
        self.blocks = nn.ModuleList(Block(cfg) for _ in range(cfg.layers))
        self.norm = RMSNorm(cfg.width)
        self.output = nn.Linear(cfg.width, cfg.vocab, bias=False)
        self.apply(self._init)

    @staticmethod
    def _init(layer: nn.Module) -> None:
        if isinstance(layer, (nn.Linear, nn.Embedding)):
            nn.init.normal_(layer.weight, std=0.02)

    def forward(self, ids: torch.Tensor) -> torch.Tensor:
        if ids.ndim != 2 or not 0 < ids.shape[1] <= self.cfg.context:
            raise ValueError("Sequência vazia, dimensão inválida ou contexto excedido")
        x = self.embedding(ids)
        for block in self.blocks:
            if self.training and self.gradient_checkpointing:
                from torch.utils.checkpoint import checkpoint
                x = checkpoint(block, x, use_reentrant=False)
            else:
                x = block(x)
        return self.output(self.norm(x))

    @torch.no_grad()
    def generate(self, prompt: str, limit: int = 64) -> str:
        """Geração greedy experimental; falha em excesso de contexto, sem truncar."""
        tokens = [ByteCodec.bos, *ByteCodec.encode(prompt)]
        if not 1 <= limit or len(tokens) + limit > self.cfg.context:
            raise ValueError("Prompt + saída ultrapassam o contexto")
        self.eval()
        result = []
        for _ in range(limit):
            batch = torch.tensor([tokens], device=self.embedding.weight.device)
            value = int(self(batch)[0, -1].argmax())
            if value == ByteCodec.eos:
                break
            result.append(value)
            tokens.append(value)
        return ByteCodec.decode(result)

    def save(self, path: Path, metadata: dict) -> None:
        """Checkpoint local com declaração explícita de estágio experimental."""
        payload = {"config": asdict(self.cfg), "weights": self.state_dict(),
                   "metadata": {**metadata, "production_ready": False,
                                "pretrained_weights": False, "format": 1}}
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        torch.save(payload, temp)
        temp.replace(path)

    @classmethod
    def load(cls, path: Path) -> tuple["NativeLM", dict]:
        """Carrega tensores com weights_only, sem desserialização arbitrária."""
        payload = torch.load(path, map_location="cpu", weights_only=True)
        if payload["metadata"].get("format") != 1:
            raise ValueError("Formato de checkpoint não suportado")
        model = cls(ModelConfig(**payload["config"]))
        model.load_state_dict(payload["weights"], strict=True)
        if not all(torch.isfinite(p).all() for p in model.parameters()):
            raise ValueError("Checkpoint contém pesos não finitos")
        return model, payload["metadata"]

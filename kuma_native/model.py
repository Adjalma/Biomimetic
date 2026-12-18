"""Decoder causal pequeno, inicializado aleatoriamente, sem pesos pré-treinados.

Usa operações PyTorch e arquitetura conhecida (RMSNorm, RoPE, SwiGLU).
Não reivindica uma nova descoberta de arquitetura ou inteligência biológica.
"""

from dataclasses import asdict, dataclass
from collections.abc import Callable
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from .utf8_decoding import Utf8Continuation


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


def rotary(x: torch.Tensor, offset: int = 0) -> torch.Tensor:
    """RoPE em pares adjacentes, base 10000, sem estado treinável."""
    d = x.shape[-1]
    inv = 10000.0 ** (-torch.arange(0, d, 2, device=x.device).float() / d)
    phase = torch.arange(offset, offset + x.shape[-2], device=x.device).float()[:, None] * inv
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

    def feed_forward(self, value):
        return self.down(F.silu(self.gate(value)) * self.up(value))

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
        return x + self.feed_forward(z)


    def forward_cached(self, x: torch.Tensor, cache=None, *, attention_mask=None,
                       cache_position=None, cache_capacity=None):
        """Inference-only KV cache; prefill or one new token per step."""
        b, t, d = x.shape
        if cache is not None and t != 1:
            raise ValueError("Cached decode requires one token")
        z = self.attn_norm(x)
        def heads(layer):
            return layer(z).view(b, t, self.heads, d // self.heads).transpose(1, 2)
        offset = 0 if cache is None else cache[0].shape[-2]
        if cache_position is not None:
            offset = cache_position
        q = rotary(heads(self.q), offset)
        k = rotary(heads(self.k), offset)
        v = heads(self.v)
        if cache_capacity is not None:
            if cache is None:
                shape = (*k.shape[:-2], cache_capacity, k.shape[-1])
                cache = (k.new_empty(shape), v.new_empty(shape))
            end = offset + t
            cache[0][..., offset:end, :].copy_(k)
            cache[1][..., offset:end, :].copy_(v)
            k, v = (buffer[..., :end, :] for buffer in cache)
        elif cache is not None:
            k = torch.cat((cache[0], k), dim=-2)
            v = torch.cat((cache[1], v), dim=-2)
        attention = F.scaled_dot_product_attention(
            q, k, v, attn_mask=attention_mask, is_causal=t > 1 and attention_mask is None
        )
        x = x + self.o(attention.transpose(1, 2).contiguous().view(b, t, d))
        z = self.ffn_norm(x)
        return x + self.feed_forward(z), cache if cache_capacity is not None else (k, v)


@dataclass(frozen=True)
class InferenceCache:
    buffers: list[tuple[torch.Tensor, torch.Tensor]]
    position: int
    capacity: int


class NativeLM(nn.Module):
    """Modelo de pesquisa; não está habilitado como gerador contratual do GPS."""

    block_type = Block

    def __init__(self, cfg: ModelConfig = ModelConfig()) -> None:
        super().__init__()
        self.cfg = cfg
        self.gradient_checkpointing = False
        self.embedding = nn.Embedding(cfg.vocab, cfg.width)
        self.blocks = nn.ModuleList(self.block_type(cfg) for _ in range(cfg.layers))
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
    def forward_cached(self, ids: torch.Tensor, caches=None, *, valid_tokens=None):
        if self.training:
            raise ValueError("KV cache is inference only")
        if ids.ndim != 2 or not ids.shape[1]:
            raise ValueError("Invalid cached input")
        if caches is not None and (len(caches) != len(self.blocks) or ids.shape[1] != 1):
            raise ValueError("Invalid caches or decode length")
        offset = 0 if caches is None else caches[0][0].shape[-2]
        if offset + ids.shape[1] > self.cfg.context:
            raise ValueError("Context exceeded")
        attention_mask = None
        if valid_tokens is not None:
            length = offset + ids.shape[1]
            if valid_tokens.shape != (ids.shape[0], length) or valid_tokens.dtype != torch.bool:
                raise ValueError('Invalid cached attention mask')
            attention_mask = valid_tokens[:, None, None, :]
            if caches is None:
                positions = torch.arange(length, device=ids.device)
                causal = positions[:, None] >= positions[None, :]
                identity = positions[:, None] == positions[None, :]
                attention_mask = (attention_mask & causal) | (~valid_tokens[:, None, :, None] & identity)
        x = self.embedding(ids)
        updated = []
        for i, block in enumerate(self.blocks):
            x, cache = block.forward_cached(x, None if caches is None else caches[i], attention_mask=attention_mask)
            updated.append(cache)
        return self.output(self.norm(x)), updated

    def generate(self, prompt: str, limit: int = 64, *, use_cache: bool = True,
                 valid_utf8: bool = False) -> str:
        """Geração greedy experimental; falha em excesso de contexto, sem truncar."""
        text, _ = self.complete(prompt, limit, use_cache=use_cache, valid_utf8=valid_utf8)
        return text

    @torch.inference_mode()
    def forward_inference(self, ids: torch.Tensor, cache: InferenceCache | None = None, *,
                          capacity: int | None = None):
        """Single-request decode with an append-only KV buffer and last-token logits."""
        if self.training or ids.ndim != 2 or ids.shape[0] != 1 or not ids.shape[1]:
            raise ValueError("Inference cache requires one nonempty sequence in eval mode")
        position = 0
        if cache is not None:
            if ids.shape[1] != 1:
                raise ValueError("Cached decode requires one token")
            position, capacity = cache.position, cache.capacity
        end = position + ids.shape[1]
        if capacity is None or not end <= capacity <= self.cfg.context:
            raise ValueError("Invalid inference cache capacity")
        x = self.embedding(ids)
        buffers = []
        for i, block in enumerate(self.blocks):
            x, entries = block.forward_cached(x, None if cache is None else cache.buffers[i],
                                             cache_position=position, cache_capacity=capacity)
            buffers.append(entries)
        return self.output(self.norm(x[:, -1:])), InferenceCache(buffers, end, capacity)

    @torch.no_grad()
    def complete(self, prompt: str, limit: int, *, use_cache: bool = True,
                 valid_utf8: bool = False, temperature: float = 0.0,
                 preallocate_cache: bool = False) -> tuple[str, bool]:
        """Return generated text and whether the model emitted its end token."""
        tokens = [ByteCodec.bos, *ByteCodec.encode(prompt)]
        if not 1 <= limit or len(tokens) + limit > self.cfg.context:
            raise ValueError("Prompt + saída ultrapassam o contexto")
        self.eval()
        result = []
        caches = None
        capacity = len(tokens) + limit
        utf8 = Utf8Continuation() if valid_utf8 else None
        for index in range(limit):
            batch = torch.tensor([tokens if caches is None else tokens[-1:]], device=self.embedding.weight.device)
            if use_cache and preallocate_cache:
                logits, caches = self.forward_inference(batch, caches, capacity=capacity)
            elif use_cache:
                logits, caches = self.forward_cached(batch, caches)
            else:
                logits = self(batch)
            next_logits = logits[0, -1]
            if temperature:
                if utf8:
                    next_logits = utf8.allowed_logits(next_logits, limit - index)
                scores = (next_logits - next_logits.max()) / temperature
                value = int(torch.multinomial(scores.softmax(-1), 1))
                if utf8 and value != ByteCodec.eos:
                    utf8.consume(value - 3)
            else:
                value = utf8.choose(next_logits, limit - index) if utf8 else int(next_logits.argmax())
            if value == ByteCodec.eos:
                return ByteCodec.decode(result), True
            result.append(value)
            tokens.append(value)
        return ByteCodec.decode(result), False

    @torch.inference_mode()
    def generate_many(self, prompts: list[str], limit: int = 64, *, valid_utf8: bool = False,
                      prefix_ok: Callable[[str], bool] | None = None) -> list[str]:
        """Greedy decoding for independent prompts that share weights and a generation budget."""
        if not prompts or limit < 1:
            raise ValueError('At least one prompt and a positive budget are required')
        if prefix_ok is not None and not valid_utf8:
            raise ValueError('Prefix checking requires valid UTF-8 decoding')
        prefixes = [[ByteCodec.bos, *ByteCodec.encode(prompt)] for prompt in prompts]
        size = max(map(len, prefixes))
        if size + limit > self.cfg.context:
            raise ValueError('Prompt and output exceed the model context')
        self.eval()
        device = self.embedding.weight.device
        batch = torch.tensor([[ByteCodec.pad] * (size - len(prefix)) + prefix for prefix in prefixes], device=device)
        lengths = torch.tensor([len(prefix) for prefix in prefixes], device=device)
        columns = torch.arange(size + limit, device=device)
        valid = columns[None, :] >= (size - lengths[:, None])
        buffers = [[] for _ in prompts]
        ended = [False] * len(prompts)
        utf8_states = [Utf8Continuation() for _ in prompts] if valid_utf8 else None
        caches = None
        for index in range(limit):
            logits, caches = self.forward_cached(batch, caches, valid_tokens=valid[:, :size + index])
            if utf8_states is None:
                selected = logits[:, -1].argmax(-1).tolist()
            else:
                selected = [ByteCodec.eos if done else state.choose(row, limit - index)
                            for done, state, row in zip(ended, utf8_states, logits[:, -1])]
            for row, value in enumerate(selected):
                if value == ByteCodec.eos:
                    ended[row] = True
                if not ended[row]:
                    buffers[row].append(value)
                    if prefix_ok is not None and not utf8_states[row].pending:
                        ended[row] = not prefix_ok(ByteCodec.decode(buffers[row]))
            if all(ended):
                break
            batch = torch.tensor(selected, device=device).unsqueeze(-1)
        return [ByteCodec.decode(reply) for reply in buffers]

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

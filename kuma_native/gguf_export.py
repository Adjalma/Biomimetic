"""Exportação F32 de pesos próprios para GGUF v3 (layout de decoder Llama).

O nome de arquitetura do formato não significa uso de pesos Meta/Llama.
A compatibilidade de metadados não substitui testes de inferência num runner.
"""

from pathlib import Path
import struct

import torch

from .model import NativeLM


def _string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _value(kind: int, value: object) -> bytes:
    if kind == 8:
        return _string(str(value))
    if kind == 9:
        element_kind, items = value
        return struct.pack("<IQ", element_kind, len(items)) + b"".join(
            _value(element_kind, item) for item in items
        )
    return struct.pack({4: "<I", 5: "<i", 6: "<f", 7: "<?"}[kind], value)


def export_gguf(model: NativeLM, path: Path) -> None:
    """Escreve tensores completos, alinhamento 32, sem quantização ou downloads."""
    cfg = model.cfg
    metadata = {
        "general.architecture": (8, "llama"),
        "general.name": (8, "KUMA experimental - own random-initialized weights"),
        "general.file_type": (4, 0),
        "kuma.production_ready": (7, False),
        "kuma.pretrained_weights": (7, False),
        "llama.context_length": (4, cfg.context),
        "llama.embedding_length": (4, cfg.width),
        "llama.block_count": (4, cfg.layers),
        "llama.feed_forward_length": (4, cfg.hidden),
        "llama.attention.head_count": (4, cfg.heads),
        "llama.attention.head_count_kv": (4, cfg.heads),
        "llama.attention.layer_norm_rms_epsilon": (6, 1e-5),
        "llama.rope.dimension_count": (4, cfg.width // cfg.heads),
        "llama.rope.freq_base": (6, 10000.0),
        "tokenizer.ggml.model": (8, "llama"),
        "tokenizer.ggml.tokens": (9, (8, ["<unk>", "<s>", "</s>"] +
                                      [f"<0x{i:02X}>" for i in range(256)])),
        "tokenizer.ggml.scores": (9, (6, [0.0] * cfg.vocab)),
        "tokenizer.ggml.token_type": (9, (5, [2, 3, 3] + [6] * 256)),
        "tokenizer.ggml.bos_token_id": (4, 1),
        "tokenizer.ggml.eos_token_id": (4, 2),
        "tokenizer.ggml.unknown_token_id": (4, 0),
        "tokenizer.ggml.add_bos_token": (7, True),
        "tokenizer.ggml.add_eos_token": (7, False),
        "tokenizer.ggml.add_space_prefix": (7, False),
        "tokenizer.ggml.remove_extra_whitespaces": (7, False),
    }
    tensors = {"token_embd.weight": model.embedding.weight,
               "output_norm.weight": model.norm.weight, "output.weight": model.output.weight}
    mapping = {"attn_norm": "attn_norm", "ffn_norm": "ffn_norm", "q": "attn_q",
               "k": "attn_k", "v": "attn_v", "o": "attn_output", "gate": "ffn_gate",
               "up": "ffn_up", "down": "ffn_down"}
    for index, block in enumerate(model.blocks):
        for source, dest in mapping.items():
            tensors[f"blk.{index}.{dest}.weight"] = getattr(block, source).weight
    header = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(metadata))
    for key, (kind, value) in metadata.items():
        header += _string(key) + struct.pack("<I", kind) + _value(kind, value)
    data = bytearray()
    for name, tensor in tensors.items():
        if not torch.isfinite(tensor).all():
            raise ValueError("Não é possível exportar pesos não finitos")
        header += _string(name) + struct.pack("<I", tensor.ndim)
        header += struct.pack("<" + "Q" * tensor.ndim, *reversed(tensor.shape))
        header += struct.pack("<IQ", 0, len(data))
        data.extend(tensor.detach().cpu().float().numpy().astype("<f4").tobytes())
        data.extend(b"\0" * (-len(data) % 32))
    header += b"\0" * (-len(header) % 32)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(header + data)
    temp.replace(path)

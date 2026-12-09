"""Episódios supervisionados com fontes locais e separação por contrato/família."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

import torch

from .model import ByteCodec


@dataclass(frozen=True)
class Example:
    id: str
    family: str
    contract: str
    split: str
    role: str
    source: str
    source_sha256: str
    prompt: str
    target: str
    provenance: str
    reviewed_by: str


def read_examples(path: Path, source_root: Path, allow_synthetic: bool = False) -> list[Example]:
    """Não ingere automaticamente conversas ou notas como fatos/pares aprovados."""
    examples = []
    root = source_root.resolve(strict=True)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        example = Example(**json.loads(line))
        if not all(isinstance(v, str) and v.strip() for v in vars(example).values()):
            raise ValueError("Todos os campos devem ser strings não vazias")
        if example.split not in {"train", "validation", "test"} or example.role not in {"support", "query"}:
            raise ValueError("Split ou papel inválido")
        if example.provenance != "human_reviewed" and not (
            allow_synthetic and example.provenance == "synthetic_test"
        ):
            raise ValueError("Exemplo não revisado; sintéticos exigem opção explícita")
        relative = Path(example.source)
        if relative.is_absolute():
            raise ValueError("A fonte deve ser relativa à raiz autorizada")
        source = (root / relative).resolve(strict=True)
        if not source.is_relative_to(root) or not source.is_file():
            raise ValueError("Fonte fora da raiz autorizada")
        digest = sha256(source.read_bytes()).hexdigest()
        if digest != example.source_sha256:
            raise ValueError("Hash da fonte divergente")
        examples.append(example)
    validate_partition(examples)
    return examples


def validate_partition(examples: list[Example]) -> None:
    """Também verifica vazamentos ao combinar dados novos com memória de replay."""
    if not examples:
        raise ValueError("Dataset vazio")
    ids: set[str] = set()
    ownership: dict[tuple[str, str], str] = {}
    for example in examples:
        if example.id in ids:
            raise ValueError("ID duplicado")
        ids.add(example.id)
        # Contratos/famílias ficam inteiros em um split; versões de uma fonte
        # devem compartilhar contract. Duplicatas exatas não cruzam support/query.
        content = sha256((example.prompt + "\0" + example.target).encode()).hexdigest()
        for kind, key, owner in (
            ("family", example.family, example.split),
            ("contract", example.contract, example.split),
            ("source", example.source_sha256, example.split + "/" + example.role),
            ("content", content, example.split + "/" + example.role),
        ):
            old = ownership.setdefault((kind, key), owner)
            if old != owner:
                raise ValueError(f"Vazamento entre conjuntos: {kind}")


def batch(examples: list[Example], context: int, device: torch.device) -> tuple[torch.Tensor, torch.Tensor]:
    """Perda só nos alvos; não aprende a copiar o prompt como resposta."""
    if not examples:
        raise ValueError("Lote vazio")
    rows, labels = [], []
    for e in examples:
        prefix = [ByteCodec.bos, *ByteCodec.encode(e.prompt)]
        suffix = [*ByteCodec.encode(e.target), ByteCodec.eos]
        tokens = prefix + suffix
        if len(tokens) - 1 > context:
            raise ValueError(f"Contexto excedido no exemplo {e.id}; não houve truncamento")
        rows.append(tokens[:-1])
        labels.append([-100] * (len(prefix) - 1) + suffix)
    length = max(map(len, rows))
    x = [r + [ByteCodec.pad] * (length - len(r)) for r in rows]
    y = [r + [-100] * (length - len(r)) for r in labels]
    return torch.tensor(x, device=device), torch.tensor(y, device=device)


def episodes(examples: list[Example], split: str) -> list[tuple[list[Example], list[Example]]]:
    """Agrupa tarefas por família com adaptação e avaliação separadas."""
    groups: dict[str, dict[str, list[Example]]] = {}
    for e in examples:
        if e.split == split:
            groups.setdefault(e.family, {"support": [], "query": []})[e.role].append(e)
    if not groups or any(not v["support"] or not v["query"] for v in groups.values()):
        raise ValueError(f"Cada família de {split} precisa de support e query")
    return [(v["support"], v["query"]) for _, v in sorted(groups.items())]

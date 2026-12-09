"""Memória documental versionada e replay explícito de exemplos revisados."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path

from .data import Example, episodes, read_examples, validate_partition


def with_replay(current: list[Example], memory: list[Example]) -> list[Example]:
    """Revisita famílias antigas sem transformar validação/teste em treinamento.

    Não deduplica silenciosamente nem admite duas versões do mesmo ID. O usuário
    precisa preparar conjuntos compatíveis; revisar não é aprender resposta própria.
    """
    if not memory or any(e.split != "train" for e in memory):
        raise ValueError("Replay deve conter somente exemplos de treino")
    # Exige episódios completos; query antiga continua fora do gradiente.
    episodes(memory, "train")
    combined = [*current, *memory]
    validate_partition(combined)
    return combined


def snapshot(dataset: Path, source_root: Path, output: Path,
             allow_synthetic: bool = False) -> dict:
    """Copia exemplos e fontes verificadas; não sobrescreve snapshots existentes.

    O manifesto é escrito por último. Cópia local não protege contra perda de
    disco nem substitui backup externo. Snapshot incompleto nunca ganha manifesto.
    """
    examples = read_examples(dataset, source_root, allow_synthetic)
    root = source_root.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    (output / "sources").mkdir()
    rows, sources = [], {}
    for example in examples:
        origin = (root / example.source).resolve(strict=True)
        if not origin.is_relative_to(root):
            raise ValueError("Fonte mudou para fora da raiz durante snapshot")
        raw = origin.read_bytes()
        if sha256(raw).hexdigest() != example.source_sha256:
            raise ValueError("Fonte mudou durante snapshot")
        relative = f"sources/{example.source_sha256}.source"
        if relative not in sources:
            with (output / relative).open("xb") as stream:
                stream.write(raw)
            sources[relative] = example.source_sha256
        rows.append(asdict(replace(example, source=relative)))
    payload = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    (output / "examples.jsonl").write_text(payload, encoding="utf-8")
    manifest = {"format": 1, "model": "KUMA", "training_performed": False,
                "examples": len(rows), "sources": sources,
                "dataset_sha256": sha256(payload.encode("utf-8")).hexdigest()}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest

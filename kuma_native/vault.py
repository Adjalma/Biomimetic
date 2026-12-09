"""Inventário somente leitura de um cofre Obsidian, sem executar suas notas."""

from hashlib import sha256
from pathlib import Path


def inventory(root: Path, max_bytes: int = 5_000_000) -> dict:
    """Registra fontes e limitações; não transforma notas em exemplos aprovados."""
    root = root.resolve(strict=True)
    if not root.is_dir() or max_bytes < 1:
        raise ValueError("Raiz deve ser diretório; limite deve ser positivo")
    records = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(p.startswith(".") for p in relative.parts) or not path.is_file():
            continue
        if path.suffix.lower() not in {".md", ".txt", ".pdf", ".docx", ".xlsx", ".xlsm"}:
            continue
        row = {"source": relative.as_posix(), "review_status": "not_reviewed",
               "training_eligible": False}
        try:
            real = path.resolve(strict=True)
            if not real.is_relative_to(root):
                row["status"] = "outside_root_rejected"
            elif real.stat().st_size > max_bytes:
                row["status"] = "size_limit_exceeded"
            else:
                # Limite também na leitura, caso o arquivo cresça após stat().
                with real.open("rb") as stream:
                    raw = stream.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    row["status"] = "size_limit_exceeded"
                else:
                    row.update(bytes=len(raw), sha256=sha256(raw).hexdigest())
                    if path.suffix.lower() in {".md", ".txt"}:
                        text = raw.decode("utf-8-sig")
                        row.update(status="text_read" if text.strip() else "empty",
                                   characters=len(text))
                    else:
                        row["status"] = "requires_document_extractor"
        except (OSError, UnicodeError) as exc:
            row.update(status="read_error", error_type=type(exc).__name__)
        records.append(row)
    return {"mode": "read_only_inventory", "training_performed": False,
            "files": records, "file_count": len(records)}

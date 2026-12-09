"""A leitura das notas não deve escrever nelas nem aprovar seu conteúdo."""
from pathlib import Path
import json
import subprocess
import sys

import pytest

from kuma_native.vault import inventory


def test_inventory_is_read_only_and_records_limits(tmp_path: Path) -> None:
    root = tmp_path / "vault"; root.mkdir()
    note = root / "regra.md"; note.write_text("# Medição\nExemplo, não norma confirmada.")
    original = note.read_bytes()
    (root / "empty.md").write_text("")
    (root / "bad.txt").write_bytes(b"\xff\xff")
    (root / "huge.md").write_text("x" * 101)
    (root / "table.xlsx").write_bytes(b"not an actual workbook")
    (root / ".env").write_text("EXAMPLE_SECRET=do-not-index")
    hidden = root / ".obsidian"; hidden.mkdir(); (hidden / "config.md").write_text("ignore")
    outside = tmp_path / "other.md"; outside.write_text("outside")
    (root / "link.md").symlink_to(outside)
    report = inventory(root, max_bytes=100)
    records = {r["source"]: r for r in report["files"]}
    assert report["file_count"] == 6
    assert records["regra.md"]["status"] == "text_read"
    assert records["empty.md"]["status"] == "empty"
    assert records["bad.txt"]["status"] == "read_error"
    assert records["huge.md"]["status"] == "size_limit_exceeded"
    assert records["table.xlsx"]["status"] == "requires_document_extractor"
    assert records["link.md"]["status"] == "outside_root_rejected"
    assert all(not r["training_eligible"] for r in records.values())
    assert note.read_bytes() == original


def test_inventory_cli(tmp_path: Path) -> None:
    root = tmp_path / "vault"; root.mkdir(); (root / "x.md").write_text("Fonte")
    output = tmp_path / "manifest.json"
    cmd = [sys.executable, "-m", "kuma_native", "inventory", "--root", str(root), "--output", str(output)]
    subprocess.run(cmd, capture_output=True, check=True, timeout=30)
    assert json.loads(output.read_text())["training_performed"] is False
    assert subprocess.run(cmd, capture_output=True, timeout=30).returncode != 0
    with pytest.raises(ValueError): inventory(root, 0)

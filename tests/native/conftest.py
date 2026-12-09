"""Dados artificiais de teste de engenharia; não são contratos ou normas."""

from pathlib import Path
import sys

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

torch.set_num_threads(2)


from tools.make_native_smoke_dataset import make_dataset


@pytest.fixture
def dataset(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "sources"
    return make_dataset(root), root

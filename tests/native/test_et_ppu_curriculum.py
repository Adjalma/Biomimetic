from collections import Counter
from dataclasses import replace
import json

import pytest

from kuma_native.data import read_examples, validate_partition
from tools.make_et_ppu_curriculum import make_dataset


def test_curriculum_partitions_and_semantic_variants(tmp_path):
    root = tmp_path / "curriculum"
    manifest = make_dataset(root)
    train = read_examples(root / "training/examples.jsonl", root / "training", True)
    reserved = read_examples(root / "reserved/examples.jsonl", root / "reserved", True)
    validate_partition(train + reserved)
    assert Counter(x.split for x in train + reserved) == {"train": 1024, "validation": 256, "test": 256}
    assert manifest["max_tokens"] <= 4096
    assert not manifest["human_reviewed"] and not manifest["production_ready"]
    rows = {x.id: x for x in train}
    assert "não informada" in rows["ficticio-extintores-2-ppu"].target
    assert "unidade pendente" in rows["ficticio-extintores-3-medicao"].target
    assert "Manutenção autorizada" not in rows["ficticio-extintores-4-ppu"].target
    assert "Local não informado" in rows["ficticio-extintores-5-lacunas"].target
    assert "15 dias após autorização" in rows["ficticio-extintores-6-escopo"].target
    assert len(rows["ficticio-capacitacao-1-ppu"].target.splitlines()) == 2
    assert len(rows["ficticio-redes-1-ppu"].target.splitlines()) == 7
    audit = rows["ficticio-redes-1-auditoria"].target
    assert "removido o item 7" in audit and "6 | Transferência técnica" in audit
    assert all("R$" not in x.target and "USD" not in x.target for x in train + reserved)
    with pytest.raises(ValueError, match="não revisado"):
        read_examples(root / "training/examples.jsonl", root / "training")
    with pytest.raises(ValueError, match="Vazamento"):
        validate_partition(train + [replace(reserved[0], family=train[0].family)])
    source = root / "training" / train[0].source
    source.write_text("alterada", encoding="utf-8")
    with pytest.raises(ValueError, match="Hash"):
        read_examples(root / "training/examples.jsonl", root / "training", True)


def test_generated_dataset_is_reproducible_and_never_overwrites(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    ma, mb = make_dataset(a), make_dataset(b)
    assert ma == mb
    with pytest.raises(FileExistsError):
        make_dataset(a)

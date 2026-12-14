import pytest
from kuma_native.evidence_runtime import EvidenceMemory
from kuma_native.evidence_ppu import UnsupportedEvidence, extract_rows, render_ppu

SOURCE = 'Item 1: serviço Revisão; unidade peça; quantidade 8; aceite: ficha.'
PPU = render_ppu(extract_rows(SOURCE))

def test_memory_persists_and_is_model_version_bound(tmp_path):
    path = tmp_path / 'memory.sqlite'
    first = EvidenceMemory(path)
    first.remember(SOURCE, PPU, 'model-a', 'head-a')
    second = EvidenceMemory(path)
    assert second.recall(SOURCE, 'model-a', 'head-a') == PPU
    assert second.recall(SOURCE, 'model-a', 'head-b') is None
    assert second.recall(SOURCE.replace('8','9'), 'model-a', 'head-a') is None

def test_memory_rejects_unverified_generation(tmp_path):
    memory = EvidenceMemory(tmp_path / 'memory.sqlite')
    with pytest.raises(UnsupportedEvidence):
        memory.remember(SOURCE, PPU.replace('8','7'), 'model-a', 'head-a')
    assert memory.recall(SOURCE, 'model-a', 'head-a') is None

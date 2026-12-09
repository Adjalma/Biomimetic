"""Regressão: perda finita não basta; os pesos meta devem mudar."""
from pathlib import Path
import sys

import pytest

torch = pytest.importorskip("torch")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from systems.sistemas.sistema_meta_learning_biomimetico import BiomimeticMetaLearner


def test_fomaml_updates_initialization_using_query_gradients():
    torch.manual_seed(72)
    model = torch.nn.Linear(3, 2)
    learner = BiomimeticMetaLearner(model, adaptation_steps=2, num_classes=2)
    task = (torch.randn(6, 3), torch.tensor([0, 1, 0, 1, 0, 1]),
            torch.randn(6, 3), torch.tensor([1, 0, 1, 0, 1, 0]))
    before = {name: value.clone() for name, value in model.state_dict().items()}
    value = learner._fomaml_step([task])
    assert value > 0
    assert any(not torch.equal(value, before[name]) for name, value in model.state_dict().items())
    assert all(torch.isfinite(p).all() for p in model.parameters())


def test_fomaml_rejects_empty_support_query():
    learner = BiomimeticMetaLearner(torch.nn.Linear(3, 2), num_classes=2)
    with pytest.raises(ValueError): learner._fomaml_step([])
    with pytest.raises(ValueError):
        learner._fomaml_step([(torch.empty(0, 3), torch.empty(0, dtype=torch.long),
                              torch.randn(2, 3), torch.tensor([0, 1]))])

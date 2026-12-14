import torch

from kuma_native.question_selector import lexical_features


def test_lexical_representation_normalizes_accents_and_ignores_item_values():
    a = lexical_features('Qual é a quantidade do item 17?')
    b = lexical_features('QUAL E A QUANTIDADE DO ITEM 93')
    c = lexical_features('Qual o local da execução?')
    assert torch.equal(a, b)
    assert not torch.equal(a, c)
    torch.testing.assert_close(a.norm(), torch.tensor(1.0))

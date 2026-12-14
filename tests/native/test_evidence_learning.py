from types import SimpleNamespace
import torch
from kuma_native.evidence_learning import annotated_lines, SpanHead, features
from kuma_native.model import NativeLM, ModelConfig


def test_span_labels_preserve_utf8_and_reordered_fields():
    line = 'Entrega 7 — quantidade: 35; unidade: m²; serviço: Revisão; conferência: ficha.'
    ex = SimpleNamespace(prompt=line, target='Item | Serviço | Unidade | Quantidade\n7 | Revisão | m² | 35')
    [(text, offsets)] = list(annotated_lines([ex]))
    raw = text.encode()
    assert [raw[s:e+1].decode() for s,e in zip(offsets[::2],offsets[1::2])] == ['7','Revisão','m²','35']


def test_frozen_backbone_and_span_shapes():
    model = NativeLM(ModelConfig(width=16, heads=2, layers=1, hidden=32, context=128)).eval().requires_grad_(False)
    x = features(model, 'm²')
    assert x.shape == (3,16)
    head = SpanHead(16)
    head(x).sum().backward()
    assert all(p.grad is None for p in model.parameters())
    assert all(p.grad is not None for p in head.parameters())
    offsets = head.predict(x)
    assert all(0 <= s <= e < 3 for s,e in zip(offsets[::2], offsets[1::2]))


def test_annotation_disambiguates_repeated_unit_and_quantity():
    line = "Item 2: serviço Revisão de selo; unidade selo; quantidade 2; aceite: ficha."
    ex = SimpleNamespace(prompt=line, target="Item | Serviço | Unidade | Quantidade\n2 | Revisão de selo | selo | 2")
    [(text, offsets)] = list(annotated_lines([ex]))
    raw = text.encode()
    assert [raw[s:e+1].decode() for s,e in zip(offsets[::2],offsets[1::2])] == ['2','Revisão de selo','selo','2']
    assert offsets[4] > raw.index(b'unidade')
    assert offsets[6] > raw.index(b'quantidade')

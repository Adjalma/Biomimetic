import pytest

from kuma_native.evidence_ppu import extract_rows, render_ppu, UnsupportedEvidence


def test_preserves_reordered_explicit_facts_and_unknown_quantity():
    source = ("Documento fictício\n"
              "Item 2: serviço Revisão de selo; unidade selo; quantidade não informada; aceite: conferência.\n"
              "Item 1: serviço Limpeza de quadro; unidade m²; quantidade 18,75; aceite: ficha.")
    rows = extract_rows(source)
    assert [r.source_line for r in rows] == [3, 2]
    assert render_ppu(rows).splitlines()[1:] == [
        "1 | Limpeza de quadro | m² | 18,75",
        "2 | Revisão de selo | selo | não informada",
    ]


@pytest.mark.parametrize("source", [
    "Item 1: serviço revisão; unidade selo; aceite: ficha.",
    "Item 1: serviço revisão; unidade selo; quantidade aproximadamente 4; aceite: ficha.",
    "Item 1: serviço revisão; unidade selo; quantidade 4; aceite: ficha.\nItem 1: serviço revisão; unidade selo; quantidade 7; aceite: ficha.",
    "Sem itens.",
])
def test_rejects_unsupported_evidence(source):
    with pytest.raises(UnsupportedEvidence):
        extract_rows(source)


def test_does_not_silently_return_partial_table():
    source = ("Item 1: serviço Revisão; unidade selo; quantidade 5; aceite: ficha.\n"
              "Item 2: serviço Reparo; unidade peça; aceite: registro.")
    with pytest.raises(UnsupportedEvidence):
        extract_rows(source)


def test_rejects_table_injection_and_empty_fields():
    for service in ("Reparo | 999", " "):
        with pytest.raises(UnsupportedEvidence):
            extract_rows(f"Item 1: serviço {service}; unidade peça; quantidade 2; aceite: ficha.")


def test_verifier_rejects_changed_facts_and_unrequested_prices():
    from kuma_native.evidence_ppu import verify_ppu
    source = "Item 1: serviço Revisão; unidade selo; quantidade 5; aceite: ficha."
    correct = render_ppu(extract_rows(source))
    assert verify_ppu(source, correct)
    assert not verify_ppu(source, correct.replace("5", "6"))
    assert not verify_ppu(source, correct.replace("selo", "peça"))
    assert not verify_ppu(source, correct + "\nPreço: R$ 10")
    assert not verify_ppu(source, correct + "\nNorma ISO 9999")
    assert not verify_ppu("Fonte ambígua", correct)

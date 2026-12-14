import pytest

from kuma_native.grounded_reply import render_reply


def test_reply_tracks_changes_to_original_values():
    generated = 'O item [I] prevê [Q].'
    assert render_reply(generated, {'I': '26', 'Q': '18 lotes'}) == 'O item 26 prevê 18 lotes.'
    assert render_reply(generated, {'I': '54', 'Q': '67 lotes'}) == 'O item 54 prevê 67 lotes.'


@pytest.mark.parametrize('raw', [
    'O item [I] prevê 30 lotes.',
    'O item [I] prevê [Q]. O prazo é de 10 dias.',
    'O item [I] prevê [D].',
    'O item [I] prevê [Q] e [Q].',
])
def test_reply_requires_exact_references_and_no_generated_numbers(raw):
    assert render_reply(raw, {'I': '26', 'Q': '18 lotes'}) is None


def test_without_evidence_only_accepts_an_explicit_abstention():
    assert render_reply('A fonte não informa isso.', {}) == 'A fonte não informa isso.'
    assert render_reply('O pagamento vence amanhã.', {}) is None

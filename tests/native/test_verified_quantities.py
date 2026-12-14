from decimal import Decimal

import pytest

from kuma_native.verified_quantities import compare_quantities, read_quantity


@pytest.mark.parametrize(
    ('text', 'declared', 'status', 'value'),
    [
        ('103.500', 'machine', 'verified', Decimal('103.5')),
        ('103.500', 'pt-BR', 'verified', Decimal('103500')),
        ('103.500', 'unknown', 'ambiguous_format', None),
        ('0.000', 'unknown', 'verified', Decimal('0')),
        ('1.234,50', 'pt-BR', 'verified', Decimal('1234.50')),
        ('24,50', 'unknown', 'verified', Decimal('24.50')),
        ('', 'machine', 'missing', None),
        (False, 'unknown', 'invalid', None),
        ('1.45.900', 'pt-BR', 'invalid', None),
    ],
)
def test_quantity_formats_preserve_ambiguity(text, declared, status, value):
    result = read_quantity(text, declared)
    assert result.status == status
    assert result.value == value


def test_missing_and_unconfirmed_proposal_are_different_from_conflict():
    assert compare_quantities(None, 0)[0] == 'source_unconfirmed'
    assert compare_quantities(0, 0)[0] == 'equal'
    assert compare_quantities('103,50', '103.500')[0] == 'proposal_unconfirmed'
    assert compare_quantities('103,50', '103.500', ppu_format='machine')[0] == 'equal'
    assert compare_quantities('103,50', '103.500', ppu_format='pt-BR')[0] == 'different'

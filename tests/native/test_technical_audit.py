from pathlib import Path

from kuma_native.data import read_examples, validate_partition
from kuma_native.technical_audit import audit_technical_pair
from tools.make_procedure_audit_curriculum import create, scenario


def test_unknown_measurement_and_metadata_are_not_confirmed_quantities():
    for index, code in ((1, 'quantity_unconfirmed'), (7, 'quantity_conflict')):
        _, _, p, _, _ = scenario(0, index)
        result = audit_technical_pair(p['et_items'], p['proposed_ppu'], p['measurements'])
        assert result['status'] == 'review'
        assert [row['code'] for row in result['findings']] == [code]


def test_financial_fields_and_evidence_are_checked_separately():
    _, _, p, _, _ = scenario(0, 0)
    p['proposed_ppu'][0]['unitPrice'] = 0
    p['measurements'][0]['unit'] = 'hora'
    result = audit_technical_pair(p['et_items'], p['proposed_ppu'], p['measurements'])
    assert {row['code'] for row in result['findings']} == {'financial_field', 'measurement_unit_conflict'}


def test_synthetic_curriculum_is_partitioned_by_family(tmp_path):
    root = tmp_path/'d'
    summary = create(root)
    assert summary['checks_passed'] == 96
    assert [summary['splits'][s]['examples'] for s in ('train', 'validation', 'test')] == [64, 16, 16]
    all_examples = [e for path in sorted(Path(root).glob('*.jsonl'))
                    for e in read_examples(path, root, allow_synthetic=True)]
    validate_partition(all_examples)
    assert all(e.provenance == 'synthetic_test' and e.reviewed_by == 'assistant-authored-not-human-reviewed'
               for e in all_examples)

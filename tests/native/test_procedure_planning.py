import pytest

from kuma_native.procedure_planning import (
    PROCEDURE_WORDING, accept_procedure_reply, complete_verified_procedure, plan_audit, plan_procedure,
)
from tools.kuma_procedure_review import review


@pytest.fixture
def documents():
    et = {'item': '4', 'service': 'limpeza', 'unit': 'm²', 'quantity': '0,50', 'acceptance': 'vistoria'}
    ppu = {'item': '4', 'service': 'limpeza', 'unit': 'm²', 'quantity': '0.500'}
    measurement = {'item': '4', 'unit': 'm²', 'evidence': 'vistoria'}
    return [et], [ppu], [measurement]


@pytest.mark.parametrize(
    ('quantity', 'proposed', 'duplicate', 'expected'),
    [('0,50', '0.500', False, None), (None, '0', False, 'quantity_unconfirmed'),
     ('0', '5', False, 'quantity_conflict'), ('0', '0', True, 'duplicate_item')],
)
def test_verifier_data_controls_the_reply(documents, quantity, proposed, duplicate, expected):
    et, ppu, measurement = documents
    et[0]['quantity'] = quantity
    ppu[0]['quantity'] = proposed
    if duplicate:
        ppu.append(ppu[0].copy())
    plan = plan_procedure(et, ppu, measurement, '4')
    assert plan is not None and plan.code == expected
    wording = PROCEDURE_WORDING[expected][0]
    assert wording.startswith(plan.prefix.strip())
    assert accept_procedure_reply(plan, wording) == wording.replace('[I]', '4')
    wrong = next(text[0] for code, text in PROCEDURE_WORDING.items() if code != expected)
    assert accept_procedure_reply(plan, wrong) is None


def test_review_for_unknown_combined_or_wrong_scope_findings(documents):
    et, ppu, measurement = documents
    assert plan_procedure(et, ppu, measurement, '5') is None
    assert plan_procedure(et, ppu, [*measurement, measurement[0]], '4') is None
    assert plan_procedure(et, ppu, measurement, '4', 'ISO 999999') is None
    et[0]['quantity'] = None
    assert plan_procedure(et, [*ppu, ppu[0]], measurement, '4') is None
    assert accept_procedure_reply(None, 'O item [I] está coerente.') is None


def test_formats_change_only_the_evidence_that_supports_quantity_actions(documents):
    et, ppu, measurement = documents
    et[0]['quantity'], ppu[0]['quantity'] = '103,50', '103.500'
    plans, review = plan_audit(et, ppu, measurement, quantity_formats=('pt-BR', 'unknown'))
    assert not plans
    assert [(r['code'], r['quantity_status']) for r in review] == [
        ('proposal_quantity_unconfirmed', 'ambiguous_format')]
    plans, review = plan_audit(et, ppu, measurement, quantity_formats=('pt-BR', 'machine'))
    assert not review and plans[0].code is None
    plans, review = plan_audit(et, ppu, measurement, quantity_formats=('pt-BR', 'pt-BR'))
    assert not review and plans[0].code == 'quantity_conflict'


def test_generation_revises_once_then_releases_only_the_audited_action(documents):
    et, ppu, measurement = documents
    et[0]['quantity'] = None
    plan = plan_procedure(et, ppu, measurement, '4')
    generated = iter(('a eliminação da quantidade do item [I].',
                      'do item [I] antes de liberar a PPU.'))
    original = 'Parecer.'
    result = complete_verified_procedure(plan, original, lambda *_: next(generated))
    assert result == {'status': 'answered', 'attempts': 2,
                      'answer': 'Peça a confirmação da quantidade do item 4 antes de liberar a PPU.'}
    repeated_error = complete_verified_procedure(plan, original, lambda *_: 'elimine a quantidade.')
    assert repeated_error == {'status': 'review', 'attempts': 2, 'answer': None}


def test_unit_correction_does_not_preserve_a_conflicting_quantity(documents):
    et, ppu, measurement = documents
    ppu[0].update(unit='caixas', quantity='15')
    plans, review = plan_audit(et, ppu, measurement)
    assert not review
    unit = next(plan for plan in plans if plan.code == 'unit_conflict')
    assert unit.related_findings == ('quantity_conflict',)
    safe, preserves_quantity = PROCEDURE_WORDING['unit_conflict']
    assert accept_procedure_reply(unit, safe) is not None
    assert accept_procedure_reply(unit, preserves_quantity) is None


def test_conflicting_duplicate_rows_require_review_before_selecting_one(documents):
    et, ppu, measurement = documents
    ppu.append({**ppu[0], 'quantity': '1.75'})
    plans, review = plan_audit(et, ppu, measurement, quantity_formats=('pt-BR', 'machine'))
    assert not plans
    assert {row['code'] for row in review} == {'duplicate_item', 'duplicate_technical_conflict'}
    assert plan_procedure(et, ppu, measurement, '4') is None


def test_equivalent_duplicates_remain_supported_for_confirmed_formats(documents):
    et, ppu, measurement = documents
    ppu.append({**ppu[0], 'quantity': '0.5000'})
    plans, review = plan_audit(et, ppu, measurement, quantity_formats=('pt-BR', 'machine'))
    assert not review
    assert [plan.code for plan in plans] == ['duplicate_item']


def test_review_expert_fallback_keeps_accepted_actions_and_validates_retries(documents):
    et,ppu,measurement=documents
    document={'et_items':et,'ppu':ppu,'measurement':measurement}
    valid=PROCEDURE_WORDING[None][0]

    def never_retry(*_):
        pytest.fail('A verified reply must not be replaced')

    baseline=review(document,lambda *_:valid,allow_guidance=False)
    assert review(document,lambda *_:valid,allow_guidance=False,write_action_retry=never_retry)==baseline
    recovered=review(document,lambda *_:'inválido',allow_guidance=False,write_action_retry=lambda *_:valid)
    row,=recovered['items']
    assert row['answer']==baseline['items'][0]['answer'] and row['mode']=='fallback_free_checked'
    stale=review(document,lambda *_:'inválido',allow_guidance=False,
                 write_action_retry=lambda *_:PROCEDURE_WORDING['financial_field'][0])
    assert stale['items'][0]['status']=='review'

from kuma_native.procedure_evidence import WORDING, accept_evidence_note, evidence_note
from kuma_native.procedure_planning import PROCEDURE_WORDING, ProcedurePlan
from tools.kuma_procedure_review import QUANTITY_CONFLICT_START, combine_review, review


def test_evidence_copy_retains_source_roles_and_local_decimal_format():
    source = {'item': '4.2', 'service': 'Reparo de instalação', 'quantity': '1.050,25', 'unit': 'm²'}
    proposal = {**source, 'quantity': '1000.50'}
    note = evidence_note(ProcedurePlan('4.2', 'quantity_conflict'), source, proposal,
                         formats=('pt-BR', 'machine'))
    assert note.values == {'I': '4.2', 'E': '1050,25 m²', 'P': '1000,50 m²'}
    assert accept_evidence_note(note, WORDING[7][0]) == (
        'A ET confirma 1050,25 m² para o item 4.2 e a PPU registra 1000,50 m². Corrija o quantitativo.'
    )
    assert accept_evidence_note(note, WORDING[7][0].replace('[E]', '[P]', 1)) is None
    assert accept_evidence_note(note, WORDING[7][0].replace('[E]', '500 m²', 1)) is None
    assert evidence_note(ProcedurePlan('4.2', 'quantity_conflict', ('unit_conflict',)), source, proposal,
                         formats=('pt-BR', 'machine')) is None


def test_local_review_uses_native_evidence_writer_only_for_verified_action():
    document = {
        'et_items': [{'item': '1', 'service': 'vedação', 'unit': 'unidade', 'quantity': None, 'acceptance': 'laudo'}],
        'ppu': [{'item': '1', 'service': 'vedação', 'unit': 'unidade', 'quantity': 0}],
        'measurement': [{'item': '1', 'unit': 'unidade', 'evidence': 'laudo'}],
    }
    result = review(document, lambda *_: '', write_evidence=lambda task: WORDING[task.group][0])
    assert result['unresolved_findings'] == []
    answer, = result['items']
    assert answer['mode'] == 'evidence_anchored'
    assert answer['answer'] == 'Confirme a quantidade do item 1 na ET. A PPU registra 0 unidades sem confirmação.'


def test_guided_retry_only_accepts_the_verified_quantity_roles():
    fact = {'item': '8', 'service': 'ajuste de filtros', 'unit': 'lote', 'quantity': 1}
    document = {
        'et_items': [{**fact, 'acceptance': 'laudo'}],
        'ppu': [{**fact, 'quantity': 2.5}],
        'measurement': [{'item': '8', 'unit': 'lote', 'evidence': 'laudo'}],
    }

    def evidence(task):
        if task.prompt.endswith(QUANTITY_CONFLICT_START):
            return ' [E] para o item [I] e a PPU registra [P]. Corrija o quantitativo.'
        return WORDING[7][0].replace('[E]', '[P]')

    guided, = review(document, lambda *_: '', write_evidence=evidence)['items']
    assert guided['mode'] == 'evidence_guided'
    assert guided['answer'] == 'A ET confirma 1 lote para o item 8 e a PPU registra 2,5 lotes. Corrija o quantitativo.'

    rejected, = review(document, lambda *_: '', write_evidence=lambda task: evidence(task).replace('[E]', '[P]'))['items']
    assert rejected['status'] == 'review'
    assert rejected['answer'] is None


def test_procedure_experts_receive_verified_actions_and_keep_extra_items_separate():
    fact = {'item': '8', 'service': 'ajuste de filtros', 'unit': 'lote', 'quantity': 1}
    document = {
        'et_items': [{**fact, 'acceptance': 'laudo'}],
        'ppu': [{**fact, 'unit': 'hora'}, {**fact, 'item': '9', 'service': 'instalação'}],
        'measurement': [{'item': '8', 'unit': 'lote', 'evidence': 'laudo'}],
    }

    def write_action(group, prompt, _):
        assert group in (2, 9)
        code = 'unit_conflict' if group == 2 else 'unanchored_item'
        subject = 'ajuste de filtros' if group == 2 else 'instalação'
        assert subject in prompt
        return PROCEDURE_WORDING[code][0]

    receipt = review(document, lambda *_: '', write_action=write_action)
    assert {(row['item'], row['verified_action'], row['status']) for row in receipt['items']} == {
        ('8', 'unit_conflict', 'answered'), ('9', 'unanchored_item', 'answered'),
    }


def test_composite_review_follows_source_order_and_requires_each_item():
    document = {'et_items': [{'item': '9'}, {'item': '3'}], 'ppu': [{'item': '3'}, {'item': '9'}]}
    rows = [{'item': '3', 'answer': 'Confirme a quantidade do item 3.'},
            {'item': '9', 'answer': 'Mantenha o item 9.'}]
    assert combine_review(document, {'items': rows, 'unresolved_findings': []}) == (
        'Mantenha o item 9. Confirme a quantidade do item 3.'
    )
    rows[0]['answer'] = None
    assert combine_review(document, {'items': rows, 'unresolved_findings': []}) is None

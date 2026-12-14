import pytest

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_quantity_pair import compare_gps_quantity_pair
from tools.kuma_procedure_review import review_gps_quantities


STAMP = '2026-12-12T13:00:00Z'


@pytest.fixture
def pair():
    et = {'id': 'et-ficticia', 'document_type': 'especificacao_tecnica', 'status': 'approved',
          'updated_at': STAMP, 'content': {'contract_number': 'C-FICTICIO-04', 'sections': [{
              'number': '6.2', 'status': 'complete', 'content': (
                  'Item 2.1: Serviço: inspeção; Unidade: lote; Quantidade: 34\n'
                  'Item 2.01: Serviço: calibração; Unidade: horas; Quantidade: 1,5\n'
                  'Item 3: Serviço: conferência; Unidade: unidade; Quantidade: 1.234'
              ),
          }]}}
    ppu = {'id': 'ppu-ficticia', 'document_type': 'planilha_precos', 'status': 'review',
           'updated_at': STAMP, 'content': {'contract_number': 'C-FICTICIO-04', 'ppu_items': [
               {'itemNumber': '2.1', 'quantity': 40, 'unit': 'lotes'},
               {'itemNumber': '2.01', 'quantity': 1.5, 'unit': 'hora'},
               {'itemNumber': '3', 'quantity': 9, 'unit': 'UN'},
               {'itemNumber': '04', 'quantity': 2, 'unit': 'UN', 'unitPrice': 9999},
           ]}}
    return et, ppu


def versions():
    return {'et_version': {'expected_id': 'et-ficticia', 'expected_updated_at': STAMP, 'source': 'et.json'},
            'ppu_version': {'expected_id': 'ppu-ficticia', 'expected_updated_at': STAMP, 'source': 'ppu.json'}}


def test_separates_et_scope_from_the_ppu_proposal(pair):
    result = compare_gps_quantity_pair(*pair, **versions())
    rows = {row['item']: row for row in result['items']}
    assert {number: row['status'] for number, row in rows.items()} == {
        '2.1': 'quantity_conflict', '2.01': 'matched_quantity', '3': 'quantity_unconfirmed',
        '4': 'unanchored_item',
    }
    assert result['documents']['ppu']['status'] == 'review'
    assert rows['2.1']['et']['quantity']['text'] == '34'
    assert rows['2.1']['et']['quantity']['ref'] == '6.2'
    assert rows['2.1']['ppu']['quantity']['text'] == '40'
    assert rows['2.1']['ppu']['quantity']['source'] == 'ppu.json'
    assert '9999' not in repr(result)


def test_different_units_and_missing_item_do_not_become_quantity_conflicts(pair):
    pair[1]['content']['ppu_items'][0]['unit'] = 'hora'
    del pair[1]['content']['ppu_items'][1]
    result = compare_gps_quantity_pair(*pair, **versions())
    rows = {row['item']: row['status'] for row in result['items']}
    assert rows['2.1'] == 'unit_conflict'
    assert rows['2.01'] == 'missing_ppu_item'


def test_preserves_case_in_units_with_distinct_prefixes(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] = section['content'].replace('Unidade: lote', 'Unidade: mA')
    pair[1]['content']['ppu_items'][0]['unit'] = 'MA'
    row = compare_gps_quantity_pair(*pair, **versions())['items'][0]
    assert row['status'] == 'unit_conflict'
    assert row['et']['unit']['text'] == 'mA' and row['ppu']['unit']['text'] == 'MA'


@pytest.mark.parametrize(('et_unit', 'ppu_unit', 'unit'), [
    ('metro quadrado', 'm2', 'm²'),
    ('m^3', 'metros cúbicos', 'm³'),
    ('metros', 'm', 'm'),
    ('quilogramas', 'kg', 'kg'),
    ('litro', 'l', 'L'),
    ('mL', 'ml', 'mL'),
])
def test_recognizes_equivalent_metric_notation_without_replacing_source_quotes(pair, et_unit, ppu_unit, unit):
    section = pair[0]['content']['sections'][0]
    section['content'] = section['content'].replace('Unidade: lote', f'Unidade: {et_unit}')
    pair[1]['content']['ppu_items'][0]['unit'] = ppu_unit
    row = compare_gps_quantity_pair(*pair, **versions())['items'][0]
    assert row['status'] == 'quantity_conflict'
    assert row['et']['unit']['text'] == row['ppu']['unit']['text'] == unit
    assert row['et']['unit']['quote'] == section['content'].splitlines()[0]
    assert row['ppu']['unit']['quote'] == ppu_unit


@pytest.mark.parametrize(('et_unit', 'ppu_unit'), [('m²', 'm³'), ('kg', 'g'), ('mL', 'ML')])
def test_keeps_different_dimensions_scales_and_prefixes_in_review(pair, et_unit, ppu_unit):
    section = pair[0]['content']['sections'][0]
    section['content'] = section['content'].replace('Unidade: lote', f'Unidade: {et_unit}')
    pair[1]['content']['ppu_items'][0]['unit'] = ppu_unit
    row = compare_gps_quantity_pair(*pair, **versions())['items'][0]
    assert row['status'] == 'unit_conflict'


def test_equates_singular_and_plural_module_units_without_changing_evidence(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] = section['content'].replace('Unidade: lote', 'Unidade: módulo')
    pair[1]['content']['ppu_items'][0]['unit'] = 'módulos'
    row = compare_gps_quantity_pair(*pair, **versions())['items'][0]
    assert row['status'] == 'quantity_conflict'
    assert row['et']['unit']['text'] == 'módulo'
    assert row['ppu']['unit']['text'] == 'módulos'


def test_renders_module_count_agreement_while_preserving_original_quotes(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] = section['content'].replace('Unidade: lote', 'Unidade: módulo')
    pair[1]['content']['ppu_items'][0].update(quantity=1, unit='módulos')
    result = compare_gps_quantity_pair(*pair, **versions())
    reviewed = review_gps_quantities(result, lambda _: 'Ajuste o item [I] na PPU de [P] para [E], conforme a ET.')
    item = reviewed['items'][0]
    assert item['answer'] == 'Ajuste o item 2.1 na PPU de 1 módulo para 34 módulos, conforme a ET.'
    assert item['et']['unit']['quote'] == section['content'].splitlines()[0]
    assert item['ppu']['unit']['quote'] == 'módulos'


def test_rejects_wrong_contract_stale_revision_and_unapproved_et(pair):
    pair[1]['content']['contract_number'] = 'C-FICTICIO-05'
    with pytest.raises(DocumentReview, match='gps_pair_different_contracts'):
        compare_gps_quantity_pair(*pair, **versions())
    params = versions()
    params['ppu_version']['expected_updated_at'] = '2026-12-11T13:00:00Z'
    with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
        compare_gps_quantity_pair(*pair, **params)
    pair[0]['status'] = 'review'
    with pytest.raises(DocumentReview, match='gps_document_unapproved'):
        compare_gps_quantity_pair(*pair, **versions())


def test_only_verified_quantity_conflicts_are_passed_to_the_writer(pair):
    result = compare_gps_quantity_pair(*pair, **versions())
    prompts = []

    def writer(note):
        prompts.append(note)
        return 'Ajuste o item [I] na PPU de [P] para [E], conforme a ET.'

    reviewed = review_gps_quantities(result, writer)
    assert len(prompts) == 1
    assert reviewed['items'][0]['answer'] == 'Ajuste o item 2.1 na PPU de 40 lotes para 34 lotes, conforme a ET.'
    assert 'answer' not in reviewed['items'][1]
    rejected = review_gps_quantities(result, lambda _: 'Ajuste o item [I] de 400 para 100.')
    assert rejected['items'][0]['answer'] is None


def test_pending_units_cannot_authorize_a_quantity_correction(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] = section['content'].replace('Unidade: lote', 'Unidade: a confirmar')
    pair[1]['content']['ppu_items'][0]['unit'] = 'a confirmar'
    result = compare_gps_quantity_pair(*pair, **versions())
    assert result['items'][0]['status'] == 'quantity_unconfirmed'

    def unexpected_authorization(_):
        pytest.fail('Uma unidade pendente chegou à redação de quantitativos')

    reviewed = review_gps_quantities(result, unexpected_authorization)
    assert 'answer' not in reviewed['items'][0]


def test_fallback_preserves_the_primary_response_and_only_uses_verified_alternative(pair):
    original = compare_gps_quantity_pair(*pair, **versions())

    def valid(note):
        return 'Ajuste o item [I] na PPU de [P] para [E], conforme a ET.'

    def forbidden(note):
        pytest.fail('A previously accepted response must never be replaced')

    protected = review_gps_quantities(original, valid, write_fallback=forbidden)
    recovered = review_gps_quantities(original, lambda note:'rascunho com 400', write_fallback=valid)
    assert recovered['items'][0]['mode'] == 'fallback_evidence_anchored'
    assert recovered['items'][0]['answer'] == protected['items'][0]['answer']
    assert recovered['items'][1:] == protected['items'][1:]


def test_reads_reordered_scope_table_and_keeps_each_original_line(pair):
    section = pair[0]['content']['sections'][0]
    row = '| 34 | 2.1 | inspeção e controle | lote | preliminar |'
    section['content'] = '\n'.join([
        'Escopo validado.',
        '| Quantitativo | Item | Descrição do serviço | Unidade | Observação |',
        '| ---: | --- | :--- | --- | --- |',
        row,
        '| 1,5 | 2.01 | calibração | horas | confirmado |',
        '| | 3 | conferência | unidade | a confirmar |',
    ])
    result = compare_gps_quantity_pair(*pair, **versions())
    items = {item['item']: item for item in result['items']}
    assert items['2.1']['status'] == 'quantity_conflict'
    assert items['2.01']['status'] == 'matched_quantity'
    assert items['3']['status'] == 'quantity_unconfirmed'
    assert items['2.1']['et']['quantity']['text'] == '34'
    assert items['2.1']['et']['quantity']['quote'] == row
    assert items['2.1']['et']['quantity']['ref'] == '6.2'


def test_duplicate_between_scope_line_and_table_requires_review(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] += '\n| Item | Serviço | Unidade | Quantidade |\n| --- | --- | --- | --- |\n| 2.1 | inspeção | lote | 34 |'
    with pytest.raises(DocumentReview, match='gps_pair_conflicting_et_scope'):
        compare_gps_quantity_pair(*pair, **versions())


def test_does_not_use_tables_with_incomplete_headers_or_fenced_examples(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] += (
        '\n\n| Item | Serviço | Unidade | Quantidade |\n| --- | --- | --- | --- |\n| 5.2 | registro | lote | 8 |'
        '\n| Item | Serviço | Unidade | Valor |\n| --- | --- | --- | --- |\n| 04 | inventário | unidade | 200 |'
        '\n\n```markdown\n| Item | Serviço | Unidade | Quantidade |\n| --- | --- | --- | --- |'
        '\n| 04 | ensaio | unidade | 5 |\n```'
    )
    result = compare_gps_quantity_pair(*pair, **versions())
    rows = {item['item']: item for item in result['items']}
    assert rows['4']['status'] == 'unanchored_item'
    assert rows['5.2']['status'] == 'missing_ppu_item'


def test_does_not_use_fenced_scope_lines_as_approved_items(pair):
    section = pair[0]['content']['sections'][0]
    section['content'] += (
        '\n\n```texto\nItem 2.1: Serviço: linha de exemplo; Unidade: lote; Quantidade: 999'
        '\nItem 04: Serviço: item inexistente; Unidade: unidade; Quantidade: 5\n```'
    )
    result = compare_gps_quantity_pair(*pair, **versions())
    rows = {item['item']: item for item in result['items']}
    assert rows['2.1']['et']['quantity']['text'] == '34'
    assert rows['4']['status'] == 'unanchored_item'

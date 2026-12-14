from copy import deepcopy
from decimal import Decimal
from unicodedata import normalize

import pytest

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import ET_SECTION_CODES, gps_document_sha256
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.gps_workflow import audit_gps_workflow, format_gps_findings


STAMP='2026-12-12T16:20:00Z'
ANCHOR='Item 1.1: Serviço: turma de ensaio; Unidade: TURMA; Quantidade: 8'


@pytest.fixture
def workflow():
    sections={name:{'status':'complete','content':f'Escopo fictício para {name}.'} for name in ET_SECTION_CODES}
    sections['activities']['content']=ANCHOR
    sections['measurement']['content']=(
        'Medição do item 1.1: Unidade: TURMA; Evento: conclusão; '
        'Evidência: lista de frequência; Aceite: validação da lista pela fiscalização'
    )
    et={'id':'et','document_type':'ET','status':'approved','updated_at':STAMP,
        'content':{'contract_number':'018-FICTICIO','collectedSections':sections}}
    ppu={'id':'ppu','document_type':'PPU','status':'review','updated_at':STAMP,
         'content':{'contract_number':'018-FICTICIO','collectedPPUItems':[
             {'itemNumber':'1.1','estimatedQuantity':8,'unit':'turma','sourceSection6Excerpt':ANCHOR}
         ]}}
    return et, ppu


def audit(workflow):
    return audit_gps_workflow(*workflow,et_version={'expected_id':'et','expected_updated_at':STAMP,'source':'et.json'},
                              ppu_version={'expected_id':'ppu','expected_updated_at':STAMP,'source':'ppu.json'})


def test_audits_quantities_and_measurement_from_their_own_sources(workflow):
    result=audit(workflow)
    assert result['status']=='checks_passed' and len(result['sections_present'])==13
    row,=result['items']
    assert row['et']['quantity']['ref']=='6'
    assert row['ppu']['quantity']['source']=='ppu.json'
    assert row['measurement']['evidence']['ref']=='11'
    assert row['measurement']['evidence']['text']=='lista de frequência'


def test_audit_cites_existing_measurement_of_an_item_missing_from_the_ppu(workflow):
    _, ppu = workflow
    ppu['content']['collectedPPUItems'] = [{'itemNumber': '1.01', 'estimatedQuantity': 8, 'unit': 'turma'}]
    result = audit(workflow)
    rows = {item['item']: item for item in result['items']}
    assert rows['1.1']['status'] == 'missing_ppu_item' and not rows['1.1']['ppu']
    assert rows['1.1']['measurement']['evidence']['text'] == 'lista de frequência'
    assert not any(row['code'] == 'unanchored_measurement' for row in result['findings'])
    assert rows['1.01']['status'] == 'unanchored_item' and not rows['1.01']['et']


def test_review_checks_the_ppu_description_even_with_a_matching_excerpt_and_quantity(workflow):
    _, ppu = workflow
    row = ppu['content']['collectedPPUItems'][0]
    row['description'] = '  TURMA de  ensaio. '
    assert audit(workflow)['status'] == 'checks_passed'
    row['description'] = 'Transporte externo'
    result = audit(workflow)
    finding, = result['findings']
    assert result['status'] == 'review' and finding['code'] == 'ppu_description_mismatch'
    assert finding['et_service']['text'] == 'turma de ensaio' and finding['et_service']['ref'] == '6'
    assert format_gps_findings(result)[0]['references'][0]['et_service']['quote'] == ANCHOR
    row['estimatedQuantity'] = 9
    quantity = next(finding for finding in audit(workflow)['findings'] if finding['code'] == 'quantity_conflict')
    assert 'Confirme o vínculo' in quantity['action']


def test_description_matching_accepts_unicode_equivalence_but_preserves_scope_words(workflow):
    et, ppu = workflow
    scope = ANCHOR.replace('turma de ensaio', 'Inspeção sem desmontagem')
    et['content']['collectedSections']['activities']['content'] = scope
    row = ppu['content']['collectedPPUItems'][0]
    row.update(description=normalize('NFD', 'INSPEÇÃO sem desmontagem.'), sourceSection6Excerpt=scope)
    assert audit(workflow)['status'] == 'checks_passed'
    row['description'] = 'Inspeção com desmontagem'
    assert [finding['code'] for finding in audit(workflow)['findings']] == ['ppu_description_mismatch']


def test_audit_explains_ambiguous_quantity_in_each_document(workflow):
    et, ppu = workflow
    section = et['content']['collectedSections']['activities']
    section['content'] = ANCHOR.replace('Quantidade: 8', 'Quantidade: 1.234')
    proposal = ppu['content']['collectedPPUItems'][0]
    proposal.update(estimatedQuantity='2.345', sourceSection6Excerpt=section['content'])
    result = audit(workflow)
    finding, = [row for row in result['findings'] if row['code'] == 'quantity_unconfirmed']
    reviews = finding['quantity_review']
    assert [(role, span['raw'], span['status'], span['source']) for role, span in reviews.items()] == [
        ('et', '1.234', 'ambiguous_format', 'et.json'), ('ppu', '2.345', 'ambiguous_format', 'ppu.json'),
    ]
    assert 'separador decimal ou de milhar' in format_gps_findings(result)[0]['answer']


def test_audit_identifies_a_separate_line_for_an_explicitly_incorporated_activity(workflow):
    et, ppu = workflow
    clause = 'A conferência das listas está incorporada ao item 1.1.'
    section = et['content']['collectedSections']['activities']
    section['content'] += '\n' + clause
    ppu['content']['collectedPPUItems'].extend((
        {'itemNumber': '1.2', 'description': 'conferência das listas', 'estimatedQuantity': 8, 'unit': 'turma'},
        {'itemNumber': '1.3', 'description': 'conferência das fichas', 'estimatedQuantity': 8, 'unit': 'turma'},
    ))
    audit_result = audit(workflow)
    finding, = [entry for entry in audit_result['findings'] if entry['code'] == 'incorporated_activity_separate_ppu']
    assert (finding['item'], finding['parent_item'], finding['ref'], finding['quote']) == ('1.2', '1.1', '6', clause)
    note = next(row for row in format_gps_findings(audit_result) if row['item'] == '1.2')
    assert 'item 1.1' in note['answer'] and any(ref.get('quote') == clause for ref in note['references'])
    assert 'entrega independente' not in note['answer'] and 'Defina o critério' not in note['answer']
    unanchored = next(row for row in format_gps_findings(audit_result) if row['item'] == '1.3')
    assert 'entrega independente' in unanchored['answer']
    alternate = 'A conferência das listas está incorporada ao item 1.4.'
    sections = et['content']['collectedSections']
    sections['6.2'] = {'content': 'Item 1.4: Serviço: vistoria; Unidade: lote; Quantidade: 3\n' + alternate}
    audit_result = audit(workflow)
    findings = [entry for entry in audit_result['findings'] if entry['code'].startswith('incorporated_activity')]
    conflict, = findings
    assert conflict['code'] == 'incorporated_activity_conflicting_parents' and conflict['item'] == '1.2'
    assert [(row['parent_item'], row['ref'], row['quote']) for row in conflict['candidates']] == [
        ('1.1', '6', clause), ('1.4', '6.2', alternate),
    ]
    sections.pop('6.2')
    section['content'] = section['content'].replace(clause, f'```\n{clause}\n```')
    assert all(row['code'] != 'incorporated_activity_separate_ppu' for row in audit(workflow)['findings'])


def test_binds_formatted_scoped_headers_without_rewriting_citations(workflow):
    et, ppu = workflow
    sections = et['content']['collectedSections']
    scope = '| 1.1 | turma de ensaio | turma | 8 |'
    measurement = '| 1.1 | turma | entrega | lista assinada | conferência pela fiscalização |'
    sections['activities']['content'] = (
        '| **Nº do item** | __Descrição__ | **Unid.** | **Qtd.** |\n'
        '| --- | --- | --- | --- |\n' + scope
    )
    sections['measurement']['content'] = (
        '| __Código do item__ | **Unidade de medida** | Marco de medição | Documento comprobatório | Critério de aceite |\n'
        '| --- | --- | --- | --- | --- |\n' + measurement
    )
    ppu['content']['collectedPPUItems'][0]['sourceSection6Excerpt'] = scope
    result = audit(workflow)
    assert result['status'] == 'checks_passed'
    row, = result['items']
    assert row['et']['quantity']['quote'] == scope
    assert row['measurement']['evidence']['quote'] == measurement
    assert row['measurement']['evidence']['text'] == 'lista assinada'
    sections['activities']['content'] = sections['activities']['content'].replace('**Unid.**', '**Quantidade**')
    with pytest.raises(DocumentReview, match='gps_pair_et_scope_unavailable'):
        audit(workflow)


def test_drafts_a_ppu_with_the_exact_source_and_reaudits_it(workflow):
    et, _ = workflow
    version = {'expected_id': 'et', 'expected_updated_at': STAMP, 'source': 'et.json',
               'expected_document_sha256': gps_document_sha256(et)}
    draft = draft_gps_ppu(et, et_version=version, ppu_id='ppu-draft', ppu_updated_at=STAMP)
    row, = draft['document']['content']['ppu_items']
    assert row == {'itemNumber': '1.1', 'description': 'turma de ensaio', 'unit': 'turmas', 'quantity': '8',
                   'sourceSection6Excerpt': ANCHOR}
    assert draft['pending'] == []
    assert draft['document']['status'] == 'draft'
    assert draft['source_et']['document_sha256'] == version['expected_document_sha256']
    checked = audit_gps_workflow(et, draft, et_version=version,
                                 ppu_version={'expected_id': 'ppu-draft', 'expected_updated_at': STAMP,
                                              'source': 'ppu-draft.json'})
    assert checked['status'] == 'checks_passed'
    assert checked['items'][0]['status'] == 'matched_quantity'


def test_audit_rejects_a_derived_ppu_tied_to_a_different_et_content(workflow):
    et, _ = workflow
    et_version = {'expected_id': 'et', 'expected_updated_at': STAMP, 'source': 'et.json'}
    draft = draft_gps_ppu(et, et_version=et_version, ppu_id='ppu-draft', ppu_updated_at=STAMP)
    ppu_version = {'expected_id': 'ppu-draft', 'expected_updated_at': STAMP, 'source': 'ppu.json'}
    revised = deepcopy(et)
    revised['content']['collectedSections']['measurement']['content'] = revised['content']['collectedSections']['measurement']['content'].replace(
        'lista de frequência', 'ata de presença'
    )
    with pytest.raises(DocumentReview, match='gps_ppu_source_et_mismatch'):
        audit_gps_workflow(revised, draft, et_version=et_version, ppu_version=ppu_version)
    flattened = {**draft['document'], 'source_et': draft['source_et']}
    with pytest.raises(DocumentReview, match='gps_ppu_source_et_mismatch'):
        audit_gps_workflow(revised, flattened, et_version=et_version, ppu_version=ppu_version)
    assert audit_gps_workflow(et, flattened, et_version=et_version, ppu_version=ppu_version)['status'] == 'checks_passed'
    imported = draft['document']
    audited = audit_gps_workflow(revised, imported, et_version=et_version, ppu_version=ppu_version)
    assert audited['status'] == 'checks_passed'
    assert audited['items'][0]['measurement']['evidence']['text'] == 'ata de presença'
    malformed = {**draft, 'source_et': {'id': 'et', 'updated_at': STAMP}}
    with pytest.raises(DocumentReview, match='gps_ppu_source_et_mismatch'):
        audit_gps_workflow(et, malformed, et_version=et_version, ppu_version=ppu_version)


def test_keeps_explicit_scope_items_with_empty_units_in_ppu_draft(workflow):
    et, _ = workflow
    scope = et['content']['collectedSections']['activities']
    partial = 'Item 1.2: Serviço: inventário de placas; Unidade:; Quantidade: 4'
    table = '| 1.3 | vistoria de etiquetas | | 6 |'
    scope['content'] = '\n'.join((ANCHOR, partial, '', '| Item | Serviço | Unidade | Quantidade |',
                                 '| --- | --- | --- | --- |', table))
    version = {'expected_id': 'et', 'expected_updated_at': STAMP, 'source': 'et.json',
               'expected_document_sha256': gps_document_sha256(et)}
    draft = draft_gps_ppu(et, et_version=version, ppu_id='ppu-draft', ppu_updated_at=STAMP)
    rows = {row['itemNumber']: row for row in draft['document']['content']['ppu_items']}
    assert list(rows) == ['1.1', '1.2', '1.3']
    assert rows['1.1']['quantity'] == '8'
    for item, quote in (('1.2', partial), ('1.3', table)):
        assert rows[item]['sourceSection6Excerpt'] == quote
        assert rows[item]['unit'] is None and rows[item]['quantity'] is None
    assert {row['item']: row['issues'] for row in draft['pending']} == {'1.2': ['unit_unconfirmed'], '1.3': ['unit_unconfirmed']}


def test_ppu_draft_keeps_ambiguous_quantity_and_financial_scope_in_review(workflow):
    et, _ = workflow
    scope = et['content']['collectedSections']['activities']
    scope['content'] += (
        '\nItem 1.2: Serviço: guarda de molduras; Unidade: m2; Quantidade: 1.234'
        '\nItem 1.3: Serviço: vistoria paga a 90 reais; Unidade: lote; Quantidade: 3'
        '\nItem 1.4: Serviço: inventário de ferramentas; Unidade: a confirmar; Quantidade:'
        '\nItem 1.5: Serviço: metragem de prova; Unidade: m^2; Quantidade: 2,75'
    )
    et['content']['collectedSections']['6.2'] = {'content': '\n'.join((
        '| Item | Serviço | Unidade | Quantidade | Preço unitário |',
        '| --- | --- | --- | --- | --- |',
        '| 1.6 | acondicionamento histórico | lote | 12 | 91,18 |',
        '',
        '| Item | Serviço | Unidade | Quantidade |',
        '| --- | --- | --- | --- |',
        '| 1.7 | preparo de estojos | lote | 3 |',
    ))}
    version = {'expected_id': 'et', 'expected_updated_at': STAMP, 'source': 'et.json'}
    draft = draft_gps_ppu(et, et_version=version, ppu_id='ppu-draft', ppu_updated_at=STAMP)
    rows = {row['itemNumber']: row for row in draft['document']['content']['ppu_items']}
    assert rows['1.2']['quantity'] is None and rows['1.2']['unit'] == 'm²'
    assert rows['1.5']['quantity'] == '2,75' and rows['1.5']['unit'] == 'm²'
    assert '90 reais' not in repr(draft) and '91,18' not in repr(draft)
    assert rows['1.3']['sourceSection6Excerpt'] is None
    assert rows['1.6']['sourceSection6Excerpt'] is None
    assert rows['1.7']['quantity'] == '3'
    assert rows['1.7']['sourceSection6Excerpt'] == '| 1.7 | preparo de estojos | lote | 3 |'
    assert {entry['item']: entry['issues'] for entry in draft['pending']} == {
        '1.2': ['quantity_unconfirmed'], '1.3': ['scope_has_financial_text'],
        '1.4': ['unit_unconfirmed', 'quantity_unconfirmed'],
        '1.6': ['scope_has_financial_text'],
    }


def test_ppu_draft_rejects_a_modified_et_with_the_same_revision_identifiers(workflow):
    et, _ = workflow
    version = {'expected_id': 'et', 'expected_updated_at': STAMP, 'source': 'et.json',
               'expected_document_sha256': gps_document_sha256(et)}
    et['content']['collectedSections']['activities']['content'] = ANCHOR.replace('Quantidade: 8', 'Quantidade: 9')
    with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
        draft_gps_ppu(et, et_version=version, ppu_id='ppu-draft', ppu_updated_at=STAMP)


def test_aligns_metric_notation_across_et_ppu_and_measurement(workflow):
    et, ppu = workflow
    sections = et['content']['collectedSections']
    scope = ANCHOR.replace('TURMA', 'metros quadrados')
    sections['activities']['content'] = scope
    measurement = sections['measurement']['content'].replace('TURMA', 'm^2')
    sections['measurement']['content'] = measurement
    ppu['content']['collectedPPUItems'][0].update(unit='m2', sourceSection6Excerpt=scope)
    result = audit(workflow)
    assert result['status'] == 'checks_passed'
    row, = result['items']
    assert row['et']['unit']['text'] == row['ppu']['unit']['text'] == 'm²'
    assert row['measurement']['unit']['text'] == 'm^2'
    assert row['measurement']['unit']['quote'] == measurement


def test_ignores_fenced_measurement_examples_and_keeps_source_quote(workflow):
    section = workflow[0]['content']['collectedSections']['measurement']
    approved = section['content']
    example = approved.replace('lista de frequência', 'modelo de recibo')
    section['content'] = f'~~~~markdown\n{example}\n~~~\n{example}\n~~~~\n{approved}'
    result = audit(workflow)
    assert result['status'] == 'checks_passed'
    row, = result['items']
    assert row['measurement']['evidence']['quote'] == approved
    section['content'] = f'```\n{example}\n```'
    result = audit(workflow)
    assert [finding['code'] for finding in result['findings']] == ['missing_measurement']
    assert 'measurement' not in result['items'][0]


def test_pins_the_et_and_ppu_content_when_the_caller_supplies_digests(workflow):
    et, ppu = workflow
    versions = {
        'et_version': {'expected_id': 'et', 'expected_updated_at': STAMP, 'source': 'et.json',
                       'expected_document_sha256': gps_document_sha256(et)},
        'ppu_version': {'expected_id': 'ppu', 'expected_updated_at': STAMP, 'source': 'ppu.json',
                        'expected_document_sha256': gps_document_sha256(ppu)},
    }
    verified = audit_gps_workflow(et, ppu, **versions)
    assert verified['documents']['et']['document_sha256'] == versions['et_version']['expected_document_sha256']
    assert verified['documents']['ppu']['document_sha256'] == versions['ppu_version']['expected_document_sha256']
    changed_et, changed_ppu = deepcopy(workflow)
    changed_et['content']['collectedSections']['measurement']['content'] += ' digital'
    changed_ppu['content']['collectedPPUItems'][0]['estimatedQuantity'] = 9
    for documents in ((changed_et, ppu), (et, changed_ppu)):
        with pytest.raises(DocumentReview, match='gps_snapshot_mismatch'):
            audit_gps_workflow(*documents, **versions)


def test_fingerprint_distinguishes_a_decimal_at_a_specific_path_from_text():
    left = {'content': {'quantity': Decimal('1.234'), 'note': '1.234'}}
    right = {'content': {'quantity': '1.234', 'note': Decimal('1.234')}}
    assert gps_document_sha256(left) != gps_document_sha256(right)
    reordered = {'content': {'note': '1.234', 'quantity': Decimal('1.234')}}
    assert gps_document_sha256(reordered) == gps_document_sha256(left)


def test_reports_money_unsupported_activities_and_measurement_mismatch(workflow):
    et, ppu=workflow
    items=ppu['content']['collectedPPUItems']
    items[0].update(estimatedQuantity=16,unitPrice=125,sourceSection6Excerpt='Material incorporado.')
    items.append({'itemNumber':'1.2','estimatedQuantity':8,'unit':'UN','description':'Lista incorporada'})
    sections=et['content']['collectedSections']
    sections['references']['status']='pending'
    sections['location']['content']='Unidade de treinamento. Reembolso fictício de R$ 500,00.'
    sections['measurement']['content']=sections['measurement']['content'].replace('TURMA','UN')
    result=audit(workflow)
    assert result['status']=='review'
    assert {(row['code'],row['item'],row['ref']) for row in result['findings']}=={
        ('missing_et_section',None,'3'),('financial_text',None,'5'),('financial_field','1.1','Item 1.1'),
        ('quantity_conflict','1.1','6'),('unconfirmed_ppu_source','1.1','Item 1.1 / trecho da ET'),
        ('measurement_unit_conflict','1.1','11'),('unanchored_item','1.2','Item 1.2'),
        ('missing_measurement','1.2','11'),
    }
    assert result['items'][0]['et']['quantity']['text']=='8'
    assert 'Confirme o vínculo da PPU com a revisão da ET' in format_gps_findings(result)[1]['answer']


@pytest.mark.parametrize('field,placeholder', [
    ('TURMA', 'pendente'),
    ('conclusão', 'a definir'),
    ('lista de frequência', 'evidência ainda não apresentada'),
    ('validação da lista pela fiscalização', 'A confirmar.'),
])
def test_leaves_measurement_with_explicit_placeholder_in_review(workflow, field, placeholder):
    et, _ = workflow
    measurement = et['content']['collectedSections']['measurement']
    measurement['content'] = measurement['content'].replace(field, placeholder, 1)
    result = audit(workflow)
    assert result['status'] == 'review'
    assert [(row['code'], row['item'], row['ref']) for row in result['findings']] == [
        ('incomplete_measurement', '1.1', '11'),
    ]
    assert result['items'][0]['et']['quantity']['text'] == '8'


def test_accepts_confirmed_criterion_that_requires_document_presentation(workflow):
    et, _ = workflow
    et['content']['collectedSections']['measurement']['content'] = (
        'Medição do item 1.1: Unidade: TURMA; Evento: conclusão; '
        'Evidência: lista de frequência; Aceite: a confirmar pela fiscalização após apresentação da lista'
    )
    assert audit(workflow)['status'] == 'checks_passed'


@pytest.mark.parametrize('field', ['conclusão', 'lista de frequência', 'validação da lista pela fiscalização'])
def test_reports_known_measurement_unit_conflict_with_another_field_pending(workflow, field):
    et, _ = workflow
    measurement = et['content']['collectedSections']['measurement']
    measurement['content'] = measurement['content'].replace('Unidade: TURMA', 'Unidade: HORA').replace(field, 'a confirmar')
    result = audit(workflow)
    assert result['status'] == 'review'
    assert {(finding['code'], finding['item'], finding['ref']) for finding in result['findings']} == {
        ('incomplete_measurement', '1.1', '11'),
        ('measurement_unit_conflict', '1.1', '11'),
    }


def test_missing_ppu_quantity_does_not_hide_unit_conflicts(workflow):
    ppu_row = workflow[1]['content']['collectedPPUItems'][0]
    ppu_row.update(estimatedQuantity=None, unit='HORA')
    result = audit(workflow)
    item, = result['items']
    assert item['status'] == 'quantity_unconfirmed'
    assert item['ppu']['unit']['quote'] == 'HORA' and 'quantity' not in item['ppu']
    assert {(row['code'], row['source'], row['ref']) for row in result['findings']} == {
        ('quantity_unconfirmed', 'et.json', '6'),
        ('unit_conflict', 'ppu.json', 'Item 1.1 / unidade'),
        ('measurement_unit_conflict', 'et.json', '11'),
    }


def test_review_note_preserves_simultaneous_findings_and_names_the_pending_field(workflow):
    et, ppu = workflow
    ppu['content']['collectedPPUItems'][0].update(estimatedQuantity=None, unit='hora')
    measurement = et['content']['collectedSections']['measurement']
    measurement['content'] = measurement['content'].replace('Unidade: TURMA', 'Unidade: hora')
    measurement['content'] = measurement['content'].replace('lista de frequência', 'a confirmar')
    result = audit(workflow)
    note, = format_gps_findings(result)
    assert note['item'] == '1.1'
    assert [(r['code'], r['source'], r['ref']) for r in note['references']] == [
        ('quantity_unconfirmed', 'et.json', '6'),
        ('unit_conflict', 'ppu.json', 'Item 1.1 / unidade'),
        ('incomplete_measurement', 'et.json', '11'),
        ('measurement_unit_conflict', 'et.json', '11'),
    ]
    incomplete = next(row for row in result['findings'] if row['code'] == 'incomplete_measurement')
    assert incomplete['pending_fields'] == ['evidence']
    assert 'Confirme a quantidade pendente nas fontes.' in note['answer']
    assert 'Verifique a unidade de medição nas duas fontes' in note['answer']
    assert 'Confirme a evidência de medição na seção 11 da ET.' in note['answer']
    assert 'condição de aceite' not in note['answer']


def test_measurement_and_ppu_agreement_cannot_override_et_scope(workflow):
    et, ppu = workflow
    ppu['content']['collectedPPUItems'][0]['unit'] = 'hora'
    section = et['content']['collectedSections']['measurement']
    section['content'] = section['content'].replace('Unidade: TURMA', 'Unidade: hora')
    result = audit(workflow)
    assert result['status'] == 'review' and result['items'][0]['status'] == 'unit_conflict'
    conflict, = [row for row in result['findings'] if row['code'] == 'measurement_unit_conflict']
    units = conflict['units']
    assert units['et_scope']['text'] == 'turma' and units['et_scope']['ref'] == '6'
    assert units['measurement']['text'] == 'hora' and units['measurement']['ref'] == '11'
    assert set(units) == {'et_scope', 'measurement'}
    note, = format_gps_findings(result)
    assert note['references'][-1]['units'] == units


MEASUREMENT_TABLE = (
    '| Evidência | Item | Condição de aceite | Evento de medição | Unidade de medição |\n'
    '| --- | --- | --- | --- | --- |\n'
    '| lista de frequência | 1.1 | validação da fiscalização | conclusão | TURMA |'
)


def test_reads_measurement_table_with_reordered_columns_and_exact_citation(workflow):
    et, _ = workflow
    et['content']['collectedSections']['measurement']['content'] = MEASUREMENT_TABLE
    result = audit(workflow)
    assert result['status'] == 'checks_passed'
    row, = result['items']
    assert row['measurement']['evidence']['text'] == 'lista de frequência'
    assert row['measurement']['evidence']['quote'] == MEASUREMENT_TABLE.splitlines()[-1]
    assert row['measurement']['evidence']['ref'] == '11'
    assert row['measurement']['acceptance']['text'] == 'validação da fiscalização'


def test_rejects_duplicate_measurement_when_a_table_repeats_a_text_criterion(workflow):
    et, _ = workflow
    et['content']['collectedSections']['measurement']['content'] += '\n\n' + MEASUREMENT_TABLE
    result = audit(workflow)
    assert [(finding['code'], finding['item']) for finding in result['findings']] == [('duplicate_measurement', '1.1')]


def test_conflicting_redactions_of_same_section_never_select_the_first_measurement(workflow):
    et, ppu = workflow
    sections = et['content']['collectedSections']
    versions = [{**section, 'number': str(index)} for index, section in enumerate(sections.values(), 1)]
    different = {**versions[10], 'content': versions[10]['content'].replace('lista de frequência', 'recibo de guarda')}
    duplicate = {**versions[10]}
    et['content'] = {'contract_number': et['content']['contract_number'], 'sections': [*versions, duplicate]}
    equivalent = audit((et, ppu))
    assert equivalent['status'] == 'checks_passed'
    assert equivalent['items'][0]['measurement']['evidence']['text'] == 'lista de frequência'
    et['content']['sections'].append(different)
    result = audit((et, ppu))
    assert result['status'] == 'review'
    assert [(row['code'], row['item'], row['ref']) for row in result['findings']] == [
        ('conflicting_et_section', None, '11'), ('conflicting_et_section', '1.1', '11'),
    ]
    assert 'measurement' not in result['items'][0]
    assert result['items'][0]['status'] == 'matched_quantity'
    et['content']['sections'] = [different, *versions, duplicate]
    overwritten = audit((et, ppu))
    assert 'measurement' not in overwritten['items'][0]
    assert result['findings'] == overwritten['findings']
    assert 'measurement' not in result['items'][0]


def test_measurement_table_keeps_unit_conflict_visible_when_acceptance_is_blank(workflow):
    et, _ = workflow
    et['content']['collectedSections']['measurement']['content'] = MEASUREMENT_TABLE.replace('validação da fiscalização', '').replace('TURMA', 'HORA')
    result = audit(workflow)
    assert {row['code'] for row in result['findings']} == {'incomplete_measurement', 'measurement_unit_conflict'}

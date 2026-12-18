import pytest

from kuma_native.gps_audit_policy import AuditPolicy, apply_audit_policy, load_audit_policies
from kuma_native.gps_demand_review import draft_review_packets
from kuma_native.gps_long_demand import draft_long_demand


def count(instruction, user):
    return len(f'Instruções: {instruction}\nPergunta: {user}\nResposta:'.encode()) + 1


def sample(rows):
    return ('Preciso contratar inspeção na Unidade Norte, em 180 dias. '
            'Use o critério de aceite de laudo assinado por entrega. Pintura fica fora do escopo.\n'
            'Escopo informado pelo demandante:\n' + '\n'.join(rows))


def draft(text):
    return draft_long_demand(text, contract='FICT-TESTE', context=4096, count=count, confirmed_sections={})


def test_long_demand_keeps_units_and_every_parcel_even_at_a_block_boundary():
    rows = [f'Inspeção do trecho {i} em São Luís | 2 | UN' for i in range(100)]
    text = sample(rows)
    result = draft(text)
    source = text.encode()
    plan = result['plan']
    assert len(plan['parts']) > 1
    assert b''.join(source[p['start_byte']:p['end_byte']] for p in plan['parts']) == source
    assert [source[p['start_byte']:p['end_byte']].decode() for p in result['parcels']] == rows
    ppu = result['ppu']['document']['content']['ppu_items']
    assert len(ppu) == 100 and all((item['quantity'], item['unit']) == ('2', 'UN') for item in ppu)
    assert '12' in result['pending'] and result['et']['status'] == 'draft'
    packets = draft_review_packets(result)
    assert all(packet['status'] == 'partial' for packet in packets)
    assert packets[1]['checks_passed']


def test_unresolved_quantity_blocks_ppu_instead_of_dropping_the_parcel():
    result = draft(sample(['Inspeção A | 2 | UN', 'Inspeção B | a confirmar | KM']))
    assert result['ppu'] is None
    assert result['unresolved'][0]['quote'] == 'Inspeção B | a confirmar | KM'


def test_interview_parses_confirmed_natural_language_without_guessing_a_second_parcel():
    request = 'Você pode montar uma ET e PPU para digitalizar o acervo de mapas?'
    assert draft(request)['pending'] == ['declared_parcel_list']
    result = draft_long_demand(request, contract='FICT-TESTE', context=4096, count=count,
                               confirmed_sections={}, confirmed_scope='Serão 4 lotes de digitalização de mapas. São 2 relatórios de controle de qualidade.')
    assert [(row['quantity'], row['unit']) for row in result['ppu']['document']['content']['ppu_items']] == [
        ('4', 'lote'), ('2', 'relatório')]
    assert result['evidence']['6']['source'] == 'entrevista confirmada'
    joined = draft_long_demand(request, contract='FICT-TESTE', context=4096, count=count,
                               confirmed_sections={}, confirmed_scope='Serão quatro lotes de mapas e dois relatórios de qualidade.')
    assert [row['quantity'] for row in joined['ppu']['document']['content']['ppu_items']] == ['4', '2']
    ambiguous = draft_long_demand(request, contract='FICT-TESTE', context=4096, count=count,
                                  confirmed_sections={}, confirmed_scope='Serão quatro lotes de mapas ou dois relatórios.')
    assert ambiguous['ppu'] is None
    assert len(ambiguous['unresolved']) == 1


def test_conflicting_acceptance_stays_pending():
    text = sample(['Inspeção A | 2 | UN']).replace(
        'Pintura fica fora do escopo.', 'Use o critério de aceite de certificado por entrega.')
    result = draft(text)
    assert '11' in result['pending']
    assert result['ppu']['document']['status'] == 'draft'
    assert draft_review_packets(result)[2]['evidence'] is None


def test_interview_acceptance_creates_measurement_for_every_parcel():
    text = ('Preciso contratar inspeção na Unidade Norte, em 180 dias.\n'
            'Entregas mensuráveis:\nInspeção A | 1,5 | KM\nInspeção B | 2 | UN')
    initial = draft(text)
    assert '11' in initial['pending']
    result = draft_long_demand(text, contract='FICT-TESTE', context=4096, count=count,
                               confirmed_sections={'11': 'Relatório assinado pelo responsável técnico.'})
    assert '11' not in result['pending']
    assert draft_review_packets(result)[1]['checks_passed']
    assert result['evidence']['11']['source'] == 'entrevista confirmada'


def test_keeps_distinct_acceptance_evidence_for_every_interview_parcel():
    text = 'Preciso de uma ET e uma PPU para a digitalização.'
    scope = 'Serão quatro lotes de digitalização e dois relatórios de qualidade.'
    choices = '6.2: Laudo de qualidade assinado\nItem 6.1: Termo de entrega com inventário'
    result = draft_long_demand(text, contract='FICT-TESTE', context=4096, count=count, confirmed_scope=scope,
                               confirmed_sections={'11': choices})
    first, second = result['et']['content']['sections'][10]['content'].splitlines()
    assert '6.1 da PPU' in first and 'Termo de entrega com inventário' in first and 'Laudo' not in first
    assert '6.2 da PPU' in second and 'Laudo de qualidade assinado' in second and 'inventário' not in second
    assert draft_review_packets(result)[1]['checks_passed']
    for incomplete in ('6.2: Laudo assinado', '6.1: Termo\n6.1: Laudo', '6.1: Termo\n6.3: Laudo'):
        pending = draft_long_demand(text, contract='FICT-TESTE', context=4096, count=count, confirmed_scope=scope,
                                    confirmed_sections={'11': incomplete})
        assert '11' in pending['pending']


def test_opinion_summary_describes_the_finding_with_its_own_evidence():
    from kuma_native.provider_api import _render_evidence_notes

    packets = draft_review_packets(draft(sample(['Inspeção A | 2 | UN'])))
    first = packets[2]
    _render_evidence_notes(packets)
    assert 'critérios pendentes' in first['explanation']
    span = {'source': 'ET', 'ref': '7', 'quote': 'Análise de riscos foi retirada.'}
    first['criteria'][0].update(result='finding', conclusion='A análise de riscos é obrigatória.', evidence=[span])
    _render_evidence_notes(packets)
    assert first['evidence'] == span
    assert first['criteria'][0]['conclusion'] in first['explanation']
    assert span['quote'] in first['explanation']


def test_evidence_prose_preserves_literal_facts_and_rebinds_ppu():
    from kuma_native.gps_evidence_prose import prose_prompt, write_tender_prose
    from kuma_native.gps_contract import gps_document_sha256

    request = sample(['Inspeção A | 2 | UN', 'Inspeção B | 3 | UN'])
    confirmed = {str(n): f'Dado confirmado {n}.' for n in range(1, 14) if n not in (6, 11)}
    original = draft_long_demand(request, contract='FICT-TESTE', context=4096, count=count,
                                 confirmed_sections=confirmed)
    et = original['et']
    sections = et['content']['sections']
    source = [row['content'] for row in sections]
    quantities = original['ppu']['document']['content']['ppu_items'].copy()
    assert sections[1]['content'] in prose_prompt(sections)
    write_tender_prose(original, 1)
    assert [row['content'].split('\n\n', 1)[1] for row in sections] == source
    assert original['ppu']['document']['content']['ppu_items'] == quantities
    assert original['ppu']['source_et']['document_sha256'] == gps_document_sha256(et)
    assert draft_review_packets(original)[1]['checks_passed']


def test_measures_each_criterion_and_cites_conflicts_without_releasing_the_draft():
    from kuma_native.provider_api import _render_evidence_notes

    result = draft(sample(['Inspeção A | 2 | KM', 'Inspeção B | 15 | KM']))
    sections = result['et']['content']['sections']
    sections[11]['content'] = 'A contratante controlará o ponto individual dos empregados da contratada.'
    result['ppu']['document']['content']['ppu_items'][1]['quantity'] = '19,5'
    packets = draft_review_packets(result)
    assert {packet['id']: len(packet['criteria']) for packet in packets} == {
        'p1_estrutura': 14, 'p2_quantitativos': 2, 'p3_checklist': 10, 'p4_riscos_mo': 14, 'p5_especialista': 3,
    }
    labor = packets[3]['criteria'][5]
    assert labor['result'] == 'finding' and labor['evidence'][0]['quote'] == sections[11]['content']
    difference = next(finding for finding in packets[1]['findings'] if finding['code'] == 'quantity_conflict')
    assert difference['calculation']['difference'] == '4,5 KM'
    _render_evidence_notes(packets)
    for packet in (packets[1], packets[4]):
        assert 'Item 6.2' in packet['explanation']
        assert 'Diferença de 4,5 KM' in packet['explanation']
        assert all(span['quote'] in packet['explanation'] for span in difference['evidence'])
        assert 'Inspeção A' not in packet['explanation']
    assert packets[1]['status'] == 'partial' and packets[4]['status'] == 'partial'


def test_continuous_service_keeps_the_quantity_opinion_pending_even_when_numbers_match():
    result = draft(sample(['Disponibilidade de posto | 2 | MÊS']))
    quantitative = draft_review_packets(result)[1]
    assert quantitative['criteria'][1]['result'] == 'pending'
    assert not quantitative['checks_passed']
    assert next(row for row in draft_review_packets(result)[3]['criteria'] if row['id'] == 'postos')['result'] == 'pending'


def test_coordinated_edits_are_cited_against_the_original_quantities():
    from kuma_native.provider_api import SourceQuantity, _check_source_quantities, _render_evidence_notes

    result = draft(sample(['Inspeção A | 9 | UN']))
    packets = draft_review_packets(result)
    assert packets[1]['checks_passed']
    items = [SourceQuantity(itemNumber='6.1', unit='UN', quantity='2')]
    _check_source_quantities(items, result['ppu']['document'], packets, source='entrevista confirmada')
    _render_evidence_notes(packets)
    for packet in (packets[1], packets[4]):
        criterion = packet['criteria'][0]
        assert criterion['result'] == 'finding'
        assert {span['quote'] for span in criterion['evidence']} >= {'2', '9'}
        assert 'entrevista confirmada' in packet['explanation']
        assert '“2”' in packet['explanation'] and '“9”' in packet['explanation']


def test_service_unit_needs_global_tender_evidence_to_settle_the_period_check():
    result = draft(sample(['Estudos e plano de drenagem | 1 | Serviço']))
    assert draft_review_packets(result)[1]['criteria'][1]['result'] == 'pending'
    confirmed = draft_review_packets(result, global_service=True)[1]
    assert confirmed['checks_passed']
    assert confirmed['criteria'][1]['result'] == 'not_applicable'

    continuous = draft(sample(['Estudos e plano de drenagem | 12 | MÊS']))
    assert draft_review_packets(continuous, global_service=True)[1]['criteria'][1]['result'] == 'pending'


def test_parcel_unit_alone_does_not_exclude_an_explicit_post_in_the_et():
    result = draft(sample(['Inspeção A | 2 | KM']))
    opinions = draft_review_packets(result)
    assert next(row for row in opinions[3]['criteria'] if row['id'] == 'postos')['result'] == 'not_applicable'
    result['et']['content']['sections'][11]['content'] = 'O posto de serviço deve estar disponível nas instalações.'
    opinions = draft_review_packets(result)
    assert next(row for row in opinions[3]['criteria'] if row['id'] == 'postos')['result'] == 'pending'


@pytest.mark.parametrize(('family', 'contract', 'parcels', 'unit', 'quantity', 'difference'), [
    ('calibração', 'FICT-CAL-73', 73, 'UN', '2', '996 unidades'),
    ('drenagem', 'FICT-DRE-84', 84, 'M', '30,5', '967,5 M'),
])
def test_long_demands_require_revision_specific_evidence_for_all_five_opinions(
    tmp_path, family, contract, parcels, unit, quantity, difference,
):
    message = (f'Preciso contratar {family} na Unidade Norte, em 180 dias.\n'
               'Pintura fica fora do escopo.\nEntregas mensuráveis:\n' +
               '\n'.join(f'Execução de {family} no segmento {i:03d} da Unidade Norte | {quantity} | {unit}'
                         for i in range(1, parcels + 1)))
    options = {'contract': contract, 'context': 4096, 'count': count}
    initial = draft_long_demand(message, **options, confirmed_sections={})
    assert '11' in initial['pending']
    answers = {key: f'Condição da seção {key} confirmada para {family}.' for key in initial['pending']}
    answers['11'] = 'Relatório assinado pelo responsável técnico.'
    result = draft_long_demand(message, **options, confirmed_sections=answers)
    assert not result['pending'] and not result['unresolved']
    assert len(result['plan']['parts']) > 1
    assert len(result['et']['content']['sections']) == 13
    items = result['ppu']['document']['content']['ppu_items']
    assert len(items) == parcels and all(item['unit'] == unit for item in items)

    quote = 'Para concluir SMS, confira o padrão integral de segurança.'
    quantitative_rule = 'Confira cada parcela entre a ET, a PPU e o critério de medição.'
    policy = AuditPolicy(contract=contract, family=family, source='Protocolo de teste fictício',
                         procedures=f'{quantitative_rule}\n{quote}',
                         rules=[{'opinion': 'p2_quantitativos', 'criterion': criterion, 'rule_quote': quantitative_rule,
                                 'operation': 'existing_check'} for criterion in ('vinculos', 'prazo')] + [
                             {'opinion': 'p3_checklist', 'criterion': 'd', 'rule_quote': quote,
                              'operation': 'reference_required', 'required_reference': 'Padrão fictício de segurança'}])
    path = tmp_path / 'policy.json'
    path.write_text(policy.model_dump_json(), encoding='utf-8')
    policies = load_audit_policies([path])
    assert policies.get(('0' * 64, family, contract)) is None
    assert policies.get((policy.digest, family, 'FICT-OUTRA')) is None

    packets = draft_review_packets(result)
    apply_audit_policy(policies[policy.digest, family, contract], result['et'], packets)
    assert len(packets) == 5
    assert [packet['id'] for packet in packets if packet['status'] == 'complete'] == ['p2_quantitativos']
    assert f'{parcels} vínculos' in packets[1]['criteria'][0]['conclusion']
    assert {span['ref'] for span in packets[1]['criteria'][0]['evidence']} == {'6', '11'}
    sms = next(row for row in packets[2]['criteria'] if row['id'] == 'd')
    assert sms['result'] == 'pending' and sms['rule']['quote'] == quote

    items[0]['quantity'] = '998'
    packets = draft_review_packets(result)
    finding = next(row for row in packets[1]['findings'] if row['code'] == 'quantity_conflict')
    assert finding['calculation']['difference'] == difference
    assert [span['text'] for span in finding['evidence']] == [quantity, '998']

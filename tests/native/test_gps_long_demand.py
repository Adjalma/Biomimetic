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


def test_measures_each_criterion_and_cites_conflicts_without_releasing_the_draft():
    result = draft(sample(['Inspeção A | 2 | KM', 'Inspeção B | 15 | KM']))
    sections = result['et']['content']['sections']
    sections[11]['content'] = 'A contratante controlará o ponto individual dos empregados da contratada.'
    result['ppu']['document']['content']['ppu_items'][0]['quantity'] = '9'
    packets = draft_review_packets(result)
    assert {packet['id']: len(packet['criteria']) for packet in packets} == {
        'p1_estrutura': 14, 'p2_quantitativos': 2, 'p3_checklist': 10, 'p4_riscos_mo': 14, 'p5_especialista': 3,
    }
    labor = packets[3]['criteria'][5]
    assert labor['result'] == 'finding' and labor['evidence'][0]['quote'] == sections[11]['content']
    difference = next(finding for finding in packets[1]['findings'] if finding['code'] == 'quantity_conflict')
    assert difference['calculation']['difference'] == '7 KM'
    assert packets[1]['status'] == 'partial' and packets[4]['status'] == 'partial'


def test_continuous_service_keeps_the_quantity_opinion_pending_even_when_numbers_match():
    result = draft(sample(['Disponibilidade de posto | 2 | MÊS']))
    quantitative = draft_review_packets(result)[1]
    assert quantitative['criteria'][1]['result'] == 'pending'
    assert not quantitative['checks_passed']
    assert next(row for row in draft_review_packets(result)[3]['criteria'] if row['id'] == 'postos')['result'] == 'pending'


def test_parcel_unit_alone_does_not_exclude_an_explicit_post_in_the_et():
    result = draft(sample(['Inspeção A | 2 | KM']))
    opinions = draft_review_packets(result)
    assert next(row for row in opinions[3]['criteria'] if row['id'] == 'postos')['result'] == 'not_applicable'
    result['et']['content']['sections'][11]['content'] = 'O posto de serviço deve estar disponível nas instalações.'
    opinions = draft_review_packets(result)
    assert next(row for row in opinions[3]['criteria'] if row['id'] == 'postos')['result'] == 'pending'

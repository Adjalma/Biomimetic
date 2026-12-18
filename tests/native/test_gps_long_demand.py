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
    assert all(p['status'] == 'partial' for p in draft_review_packets(result))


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

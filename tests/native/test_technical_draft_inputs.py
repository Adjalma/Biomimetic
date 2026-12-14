from hashlib import sha256
import json

import pytest

from tools import kuma_technical_draft
from tools.kuma_technical_draft import bind_public_facts, clauses, retry_pending_quantity


def test_minute_writer_distinguishes_confirmed_zero_and_missing_evidence():
    base = {'item': '7', 'service': 'conferência de filtros', 'location': 'Sala Nascente',
            'period': 'manhã', 'unit': 'unidades'}
    document = {'quantity_format': 'pt-BR', 'items': [
        {**base, 'quantity': '0', 'acceptance': 'laudo assinado'},
        {**base, 'item': '8', 'quantity': None, 'acceptance': None},
    ]}
    rows, pending = clauses(document)
    assert [row.group for row in rows] == [0, 1, 3, 0, 2, 4]
    assert rows[1].values == {'I': '7', 'Q': '0 unidades'}
    assert rows[4].values == {'I': '8'}
    assert pending == {'7': [], '8': ['quantity_or_unit', 'measurement_evidence']}


def test_minute_writer_suppresses_scope_when_location_is_missing():
    document = {'items': [{'item': '9.1', 'service': 'limpeza', 'period': 'abril', 'quantity': '1.500',
                           'unit': 'm²', 'acceptance': 'ficha assinada'}]}
    rows, pending = clauses(document)
    assert [row.group for row in rows] == [2, 3]
    assert pending == {'9.1': ['location', 'quantity_or_unit']}


def test_retries_only_the_rejected_quantity_clause(monkeypatch):
    tasks, _ = clauses({'items': [
        {'item': '4', 'service': 'revisão de filtros', 'location': 'depósito', 'period': 'abril', 'unit': 'unidade'},
    ]})
    parts = [{'group': group, 'technical_valid': group == 0} for group in (0, 2, 4)]

    def evaluate(_, __, retries):
        row, = retries
        assert row.group == 2
        assert row.values == {'I': '4'}
        assert 'O quantitativo de referência está pendente.' in row.prompt
        assert 'revisão de filtros' not in row.prompt
        return [{'item': row.item, 'parts': [{'group': 2, 'technical_valid': True, 'text': 'Confirme.'}]}]

    monkeypatch.setattr(kuma_technical_draft, 'evaluate', evaluate)
    retry_pending_quantity(None, None, tasks, [{'item': '4', 'parts': parts}])
    assert parts[1]['input_layout'] == 'without_subject'
    assert not parts[2]['technical_valid']


def test_public_amount_is_bound_to_its_source_and_conflicts_are_left_for_review(tmp_path):
    filename = 'purchase-items.json'
    payload = json.dumps([{'numeroItem': 7, 'quantidade': 4, 'unidadeMedida': 'Unidade', 'descricao': 'Filtro fictício'}]).encode()
    (tmp_path/filename).write_bytes(payload)
    manifest = {'purchase': {'files_sha256': {filename: sha256(payload).hexdigest()},
                             'sources': {'items': 'https://pncp.gov.br/exemplo-publico-ficticio'}}}
    (tmp_path/'manifest.json').write_text(json.dumps(manifest))
    source = {'notice': 'purchase', 'identifier': 7}
    document = {'items': [{'item': '8', 'public_item': source, 'unit': 'und'},
                          {'item': '9', 'public_item': source, 'quantity': 3}]}
    bound, evidence = bind_public_facts(document, tmp_path)
    tasks, pending = clauses(bound)
    quantity, = [row for row in tasks if row.group == 1]
    assert quantity.values == {'I': '8', 'Q': '4 unidades'}
    assert evidence['8']['quantity']['ref'] == 'Item 7 / quantidade'
    assert not evidence['9']['match'] and 'quantity_or_unit' in pending['9']
    (tmp_path/filename).write_bytes(payload.replace(b'4', b'5'))
    with pytest.raises(ValueError, match='item list changed'):
        bind_public_facts(document, tmp_path)

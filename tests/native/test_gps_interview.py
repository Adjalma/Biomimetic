from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

import pytest

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_interview import next_interview_question, recommend_interview_action
from kuma_native.gps_interview_checkpoint import load_interview_checkpoint, save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.gps_ppu_draft import draft_gps_ppu


def test_preserves_a_conflicting_confirmed_fact_and_does_not_repeat_a_known_field():
    fields={'serviceLocation':{'confirmed':{'value':'Sala A','source':'ata fictícia'},
                               'proposed':{'value':'Sala B','source':'resposta recente'}},
            'objectDescription':{'confirmed':{'value':'Inventariar acervos','source':'demanda assinada'}}}
    initial=deepcopy(fields)
    result=next_interview_question(fields,['objectDescription','serviceDuration','serviceLocation'])
    assert result['action']['action']=='resolve_conflict' and result['action']['confirmed']['value']=='Sala A'
    assert [row['field'] for row in result['confirmed']]==['objectDescription']
    assert fields==initial


def test_keeps_historical_contract_ids_as_text_without_promoting_them():
    result=recommend_interview_action('sapContractNumber',{'historical':{'value':'0004632','source':'histórico'}})
    assert result['action']=='confirm_historical_reference'
    assert '0004632' in result['question'] and 'confirmed' not in result


def test_learned_history_retry_keeps_original_reference(tmp_path, monkeypatch):
    import json
    from tools.kuma_gps_interview_writer import UnifiedKuma, write_interview

    state = {'historical': {'value': '0004632', 'source': 'ata fictícia', 'revision': '1'}}
    action = recommend_interview_action('sapContractNumber', state)
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps({'format': 'kuma-unified-profile-v1', 'checkpoint_sha256': 'a' * 64}))

    class SimulatedKuma:
        def write(self, rows, evaluate, states):
            row, = rows
            assert states[row.group] == 'historic'
            assert row.values['H'] == '0004632'
            return {'answers': {row.key: {'answer': None}}}

        def evaluate_writer(self, rows, evaluate):
            row, = rows
            assert 'Referência histórica disponível.' in row.prompt
            assert '0004632' not in row.prompt
            return {row.key: {'answer': 'O histórico registra 0004632. Qual é a referência atual?'}}

    monkeypatch.setattr(UnifiedKuma, 'from_profile', lambda *_: SimulatedKuma())
    result = write_interview(action, {}, profile)
    assert result['historical'] == state['historical']
    assert result['writing'] == 'verified_learned_writer'
    assert '0004632' in result['question'] and 'confirmed' not in result


def test_a_completed_checklist_requests_review():
    result=next_interview_question({'objectDescription':{'confirmed':{'value':'Conferir o acervo','source':'ata'}}},
                                   ['objectDescription'])
    assert result['action']['action']=='ready_for_review'


def test_annotations_to_a_question_do_not_change_interview_evidence():
    fields = {
        'objectDescription': {'confirmed': {'value': 'Inventariar mapas', 'source': 'ata vigente',
                                           'reference': {'id': 'ata-12', 'page': 4}}},
        'serviceLocation': {
            'confirmed': {'value': 'Sala do Arquivo', 'source': 'vistoria vigente'},
            'proposed': {'value': 'Galpão Norte', 'source': 'pedido recente'},
            'historical': {'value': 'Galpão Norte', 'source': 'ordem encerrada'},
        },
    }
    original = deepcopy(fields)
    result = next_interview_question(fields, ['objectDescription', 'serviceLocation'])
    assert result['action']['action'] == 'resolve_conflict'
    assert result['action']['proposal']['source'] == 'pedido recente'
    assert result['action']['historical']['source'] == 'ordem encerrada'
    result['action']['proposal']['source'] = 'anotação da interface'
    result['action']['historical']['source'] = 'anotação da interface'
    result['confirmed'][0]['confirmed']['reference']['page'] = 99
    assert fields == original


def test_repeated_historical_proposal_still_requires_current_confirmation():
    historical = {'value': '28 dias úteis', 'source': 'contrato anterior fictício', 'revision': '1'}
    proposed = {'value': '28 dias úteis', 'source': 'mensagem atual fictícia', 'revision': '2'}
    action = recommend_interview_action('serviceDuration', {'historical': historical, 'proposed': proposed})
    assert action['action'] == 'confirm_proposed_value'
    assert action['historical'] == historical and action['proposal'] == proposed
    assert 'repete o valor do histórico' in action['question'] and 'confirmed' not in action


def test_interview_checkpoint_retains_conflict_and_verifies_revision_chain(tmp_path):
    state = {
        'fields': {'serviceLocation': {'confirmed': {'value': 'Sala A', 'source': 'ata fictícia'},
                                       'proposed': {'value': 'Sala B', 'source': 'conversa recente'}}},
        'checklist': ['serviceLocation', 'serviceDuration'],
    }
    old = tmp_path / 'revision-one.json'
    new = tmp_path / 'revision-two.json'
    original = save_interview_checkpoint(old, state, interview_id='ficticia-1', revision=1)
    old_bytes = old.read_bytes()
    reloaded = load_interview_checkpoint(old, interview_id='ficticia-1', revision=1, expected_sha256=original['sha256'])
    assert next_interview_question(reloaded['fields'], reloaded['checklist'])['action']['action'] == 'resolve_conflict'
    state['fields']['serviceLocation'] = {'confirmed': {'value': 'Sala B', 'source': 'nova ata fictícia'}}
    with pytest.raises(ValueError, match='outra entrevista'):
        save_interview_checkpoint(new, state, interview_id='ficticia-2', revision=2, previous=(old, original['sha256']))
    after = save_interview_checkpoint(new, state, interview_id='ficticia-1', revision=2, previous=(old, original['sha256']))
    assert after['previous_sha256'] == original['sha256'] and old.read_bytes() == old_bytes
    assert load_interview_checkpoint(new, interview_id='ficticia-1', revision=2, expected_sha256=after['sha256']) == state
    with pytest.raises(ValueError, match='conteúdo diverge'):
        load_interview_checkpoint(old, interview_id='ficticia-1', revision=2, expected_sha256=after['sha256'])


def test_interview_checkpoint_retries_without_overwriting_a_competing_revision(tmp_path):
    path = tmp_path / 'revision.json'
    states = [
        {'fields': {'serviceDuration': {'proposed': {'value': duration, 'source': 'proposta fictícia'}}},
         'checklist': ['serviceDuration']}
        for duration in ('dez dias', 'quinze dias')
    ]

    def save(state):
        try:
            return save_interview_checkpoint(path, state, interview_id='teste-concorrente', revision=1)
        except ValueError:
            return None

    with ThreadPoolExecutor(2) as executor:
        attempts = list(executor.map(save, states))
    published, = [record for record in attempts if record is not None]
    chosen = states[attempts.index(published)]
    assert save(chosen) == published
    assert load_interview_checkpoint(path, interview_id='teste-concorrente', revision=1,
                                     expected_sha256=published['sha256']) == chosen
    assert list(tmp_path.iterdir()) == [path]


def test_et_draft_carries_only_confirmed_applicable_facts_from_selected_interview(tmp_path):
    object_fact = {'value': 'Inventariar placas fictícias', 'source': 'ata de ensaio',
                   'reference': {'id': 'ata-7'}}
    checkpoint = tmp_path / 'interview.json'
    state = {
        'checklist': ['objectDescription', 'serviceLocation', 'serviceDuration', 'measurement'],
        'fields': {
            'objectDescription': {'confirmed': object_fact},
            'serviceLocation': {'confirmed': {'value': 'Sala A', 'source': 'ata fictícia'},
                               'proposed': {'value': 'Sala B', 'source': 'nota recente fictícia'}},
            'serviceDuration': {'historical': {'value': '30 dias', 'source': 'contrato fictício 0004632'}},
            'measurement': {'confirmed': {'value': 'Ficha assinada e 500 reais', 'source': 'nota de ensaio'}},
        },
    }
    record = save_interview_checkpoint(checkpoint, state, interview_id='teste-handoff', revision=1)
    stamped = '2026-12-13T06:45:00Z'
    result = draft_et_from_interview(checkpoint, interview_id='teste-handoff', revision=1,
                                    expected_sha256=record['sha256'], et_id='et-revisao', et_updated_at=stamped,
                                    contract_number='GPS-FICTICIO-009')
    assert result['provenance'] == {'2': {'field': 'objectDescription', 'confirmed': object_fact}}
    assert {row['number']: row['status'] for row in result['document']['content']['sections']} == {
        '2': 'draft', '5': 'pending', '6': 'pending', '9': 'pending', '11': 'pending',
    }
    assert {row['reason'] for row in result['pending']} == {
        'resolve_conflict', 'confirm_historical_reference', 'financial_text', 'item_scope_required',
    }
    assert all(value not in repr(result) for value in ('Sala A', 'Sala B', '30 dias', '500 reais'))
    with pytest.raises(DocumentReview, match='gps_document_unapproved'):
        draft_gps_ppu(result, et_version={'expected_id': 'et-revisao', 'expected_updated_at': stamped, 'source': 'et.json'},
                      ppu_id='ppu-ficticia', ppu_updated_at=stamped)


def test_full_et_draft_keeps_all_sections_and_links_only_current_evidence(tmp_path):
    context = {'value': 'O acervo de mapas precisa de um inventário verificável.', 'source': 'ata fictícia de abertura'}
    activities = {'value': 'Item 1.1: Serviço: revisão de mapas; Unidade: lote; Quantidade: 4', 'source': 'escopo aprovado no ensaio'}
    measurement = {'value': ('Medição do item 1.1: Unidade: lote; Evento: entrega; Evidência: ficha assinada; '
                             'Aceite: fiscalização confirmou a ficha'), 'source': 'critério fictício vigente'}
    state = {'checklist': ['intro', 'objectDescription', 'activities', 'measurement', 'references'], 'fields': {
        'intro': {'confirmed': context},
        'activities': {'confirmed': activities},
        'measurement': {'confirmed': measurement},
        'references': {'historical': {'value': 'Norma fictícia de revisão antiga', 'source': 'ET anterior'}},
        'team': {'confirmed': {'value': 'Dado fora do checklist de ensaio', 'source': 'registro lateral'}},
    }}
    store = tmp_path / 'interview.json'
    saved = save_interview_checkpoint(store, state, interview_id='et-completa-ficticia', revision=1)
    stamp = '2026-12-13T08:42:00Z'
    result = draft_et_from_interview(store, interview_id=saved['interview_id'], revision=1, expected_sha256=saved['sha256'],
                                     et_id='minuta-ficticia', et_updated_at=stamp, contract_number='FIC-01',
                                     include_all_sections=True)
    indexed = {row['number']: row for row in result['document']['content']['sections']}
    assert list(indexed) == [str(number) for number in range(1, 14)]
    assert result['document']['status'] == 'draft'
    assert set(result['provenance']) == {'1', '6', '11'}
    assert result['provenance']['6']['confirmed'] == activities
    assert indexed['6']['content'] == activities['value'] and indexed['11']['content'] == measurement['value']
    pending = {row['section']: row['reason'] for row in result['pending']}
    assert (pending['2'], pending['3'], pending['8']) == ('request_missing', 'confirm_historical_reference', 'field_unavailable')
    assert indexed['3']['status'] == 'pending' and indexed['8']['content'] == ''
    assert 'Norma fictícia de revisão antiga' not in repr(result)

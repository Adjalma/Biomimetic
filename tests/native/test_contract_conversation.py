import pytest
import torch

from kuma_native import contract_conversation as service
from kuma_native.contract_clauses import asks_execution_status, focus_receipt
from kuma_native.public_procurement import SourceEvidence
from tools.benchmark_contract_adaptation import gate


SOURCE = (
    'Objeto: Revisão\nLocal: Sala Jacarandá\nPrazo: 24 dias\nLimite: Sem compra\n'
    'Item 17: Serviço: Medição; Unidade: lotes; Quantidade: 21\n'
    'Item 4: Serviço: Limpeza; Unidade: lotes; Quantidade: 15\n'
    'Aceite do item 4: relatório\nAceite do item 17: ficha assinada'
)


class Generator:
    def generate(self, prompt, limit):
        if 'Quantidade e unidade' in prompt:
            return 'O item [I] prevê [Q].'
        return 'O aceite do item [I] exige [A].'


def test_conversation_cites_source_and_carries_item_to_followup(monkeypatch):
    monkeypatch.setattr(service, 'question_vector',
                        lambda _, question: torch.tensor([0, 0, 10, 0, 0] if 'quantos' in question else [0, 10, 0, 0, 0], dtype=torch.float32))
    chat = service.ContractConversation(SOURCE, None, lambda x: x, Generator())
    assert chat.answer('Como comprovo?')['reason'] == 'which_item'
    first = chat.answer('São quantos lotes do item 17?')
    assert first['answer'] == 'O item 17 prevê 21 lotes.'
    second = chat.answer('E como comprovo o aceite desse item?')
    assert second['answer'] == 'O aceite do item 17 exige ficha assinada.'
    span = second['evidence']['A']
    assert SOURCE.encode()[span['start']:span['end']].decode() == 'ficha assinada'
    assert chat.answer('Como comprovo o aceite do item 77?')['reason'] == 'item_not_found'
    assert chat.answer('E como comprovo o aceite desse item?')['reason'] == 'which_item'


def test_valid_item_reference_survives_an_uncertain_turn(monkeypatch):
    monkeypatch.setattr(service, 'question_vector',
                        lambda _, question: torch.zeros(5) if 'quantos' in question else torch.tensor([0., 10., 0., 0., 0.]))
    chat = service.ContractConversation(SOURCE, None, lambda x: x, Generator())
    assert chat.answer('São quantos lotes do item 17?')['reason'] == 'uncertain_question'
    assert chat.answer('E como comprovo o aceite desse item?')['answer'] == 'O aceite do item 17 exige ficha assinada.'



def test_conversation_qualifies_item_numbers_and_rejects_unresolved_references(monkeypatch):
    monkeypatch.setattr(service, 'question_vector', lambda *_: torch.tensor([0., 0., 10., 0., 0.]))
    chat = service.ContractConversation(SOURCE, None, lambda x: x, Generator())
    assert chat.answer('Quantos lotes do item nº 04?')['answer'] == 'O item 4 prevê 15 lotes.'
    assert chat.answer('E os itens 4 e 17?')['reason'] == 'ambiguous_item'
    assert chat.answer('E desse item?')['reason'] == 'which_item'
    assert chat.answer('A quantidade do item 17.1?')['reason'] == 'item_not_found'
    assert chat.answer('Quantos lotes do item 17a?')['reason'] == 'item_not_found'
    assert chat.answer('Quantos lotes do item 0?')['reason'] == 'item_not_found'
    assert chat.answer('O quantitativo dos itens 4 a 17?')['reason'] == 'ambiguous_item'
    assert chat.answer('Item 17. Qual o quantitativo?')['answer'] == 'O item 17 prevê 21 lotes.'
    assert chat.answer('Confirma o total do item 17 que já discutimos por 30 dias?')['answer'] == 'O item 17 prevê 21 lotes.'


def test_gate_requires_novel_gain_and_preserves_each_old_family():
    assert gate({'old': 3, 'other': 4}, {'old': 3, 'other': 5}, 1, 2)
    assert not gate({'old': 3, 'other': 4}, {'old': 2, 'other': 5}, 1, 2)
    assert not gate({'old': 3}, {'old': 3}, 2, 2)


def test_execution_question_requires_an_actual_record_and_keeps_the_item(monkeypatch):
    monkeypatch.setattr(service, 'question_vector', lambda *_: torch.tensor([0., 0., 10., 0., 0.]))
    chat = service.ContractConversation(SOURCE, None, lambda x: x, Generator())
    result = chat.answer('O laudo do item 4 já foi assinado?')
    assert result['reason'] == 'execution_evidence_required'
    assert chat.answer('E a quantidade desse item?')['answer'] == 'O item 4 prevê 15 lotes.'
    assert asks_execution_status('Em que data a fatura foi paga?')
    assert asks_execution_status('O fiscal já aprovou o recebimento definitivo na prática?')
    assert asks_execution_status('O item 8.07 foi executado?')
    assert not asks_execution_status('Como o item 8.07 deve ser executado?')
    assert not asks_execution_status('Se a fatura já foi liquidada, qual é o prazo de pagamento?')
    assert not asks_execution_status('Se o fiscal já aprovou o aceite, qual é o prazo contratual?')


def test_explicit_execution_scope_and_payment_remain_bound_to_the_right_clauses():
    payment = SourceEvidence('O pagamento será efetuado em dez dias úteis',
                             'O pagamento será efetuado em dez dias úteis', 'ficticio', '8.2', 4)
    term = SourceEvidence('O prazo de vigência é de 24 meses',
                          'O prazo de vigência é de 24 meses', 'ficticio', '2.1', 2)
    chat = service.ContractConversation('', None, None, Generator(),
                                       evidence_parts=({'payment': payment, 'term': term}, {}, []))
    scope = chat.answer('Qual é o local de execução e qual o prazo desse serviço?')
    assert scope['reason'] == 'evidence_missing' and scope['route'] == 'LD'
    answer = chat.answer('Qual intervalo máximo para pagar o serviço, contado de qual evento?')
    assert answer['mode'] == 'verified_excerpt' and answer['evidence']['P']['ref'] == '8.2'


def test_temporal_reference_preserves_the_requested_receipt_stage():
    assert focus_receipt('O que o fiscal faz no recebimento inicial antes do definitivo?', 'R') == 'T'
    assert focus_receipt('Após o provisório, como se faz o recebimento definitivo?', 'TR') == 'R'
    assert focus_receipt('Compare o recebimento inicial antes do definitivo e o próprio definitivo.', 'TR') == 'TR'


def test_clause_correction_resolves_only_a_verified_gap(monkeypatch):
    monkeypatch.setattr(service, 'question_vector', lambda *_: torch.zeros(5))
    source = SourceEvidence('10 dias úteis da liquidação', '10 dias úteis da liquidação', 'ficticio', '8.2', 4)

    class ClauseWriter:
        def generate(self, prompt, limit):
            return 'A condição para pagar é esta: [P].'

    def rank(index):
        values = torch.zeros(7)
        values[index] = 6
        return lambda _: values

    current = service.ContractConversation('', None, lambda x: x, Generator(),
                                           evidence_parts=({'payment': source}, {}, []), clause_selector=rank(6),
                                           clause_correction=rank(0), clause_generator=ClauseWriter())
    question = 'Quanto tempo o órgão tem para pagar depois da liquidação?'
    answer = current.answer(question)
    assert answer['clause_correction'] and answer['evidence']['P']['ref'] == '8.2'
    current.clause_selector = rank(0)
    current.clause_correction = lambda _: pytest.fail('A verified reference should use the original selector')
    assert current.answer(question)['answer'] == answer['answer']


def test_redraft_uses_the_same_item_and_revalidates_references(monkeypatch):
    monkeypatch.setattr(service, 'question_vector', lambda *_: torch.tensor([0., 0., 10., 0., 0.]))

    class RedraftingGenerator:
        def __init__(self, second):
            self.drafts = iter(('O item [I] prevê 93 lotes.', second))

        def generate(self, prompt, limit):
            return next(self.drafts)

    question = 'Quantos lotes no item 17?'
    valid = service.ContractConversation(
        SOURCE, None, lambda x: x, RedraftingGenerator('O item [I] prevê [Q].'), retry_generation=True)
    bad = service.ContractConversation(
        SOURCE, None, lambda x: x, RedraftingGenerator('O item [I] prevê [D].'), retry_generation=True)
    result = valid.answer(question)
    assert result['answer'] == 'O item 17 prevê 21 lotes.' and result['redrafted']
    assert bad.answer(question)['reason'] == 'unsupported_generation'

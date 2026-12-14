from kuma_native.contract_clauses import extract_clause_fields, focus_clause, render_clause_reply, verified_clause_excerpt


def test_clauses_do_not_cross_main_topics_or_pdf_pages():
    raw = (
        '5.1. O prazo de entrega é de 30 dias.\n\n'
        '5.2. A garantia do objeto será de 12 meses a partir da instalação.\n\n'
        '5.3. O prazo de vigência da contratação é de ... contados da assinatura.\f'
        '7.1. Os bens serão recebidos provisoriamente no ato da entrega.\n'
        '7.3. O recebimento definitivo ocorrerá após verificação da qualidade e quantidade.\n'
        '7.16. O pagamento será efetuado no prazo de até 10 (dez) dias úteis contados da finalização da\n'
        ' liquidação da despesa.\n'
    )
    facts = extract_clause_fields([(raw, 'public.pdf')])
    assert set(facts) == {'payment', 'warranty', 'final_receipt', 'provisional_receipt'}
    assert facts['payment'].page == 2 and facts['payment'].ref == '7.16'
    assert 'liquidação da despesa' in facts['payment'].text
    assert 'instalação' in facts['warranty'].text
    assert 'ato da entrega' in facts['provisional_receipt'].text


def test_duplicate_clause_conflict_requests_review_instead_of_using_one():
    raw = '2.1. O prazo de vigência da contratação é de 24 meses contados da assinatura.'
    other = raw.replace('24', '36')
    assert extract_clause_fields([(raw, 'a'), (other, 'b')]) == {}
    facts = extract_clause_fields([(raw, 'a'), (raw, 'b')])
    assert facts['term'].source == 'a' and '24 meses' in facts['term'].text


def test_clause_rendering_requires_a_lead_about_the_verified_topic():
    values = {'P': 'O pagamento vence em 10 dias úteis'}
    assert render_clause_reply('Para o desenvolvimento: [P].', values) is None
    assert render_clause_reply('A regra de pagamento é: [P].', values) == (
        'A regra de pagamento é: O pagamento vence em 10 dias úteis.'
    )
    assert verified_clause_excerpt(values) == 'Prazo de pagamento: O pagamento vence em 10 dias úteis.'


def test_payment_deadline_preserves_receipt_as_the_timing_reference():
    assert focus_clause('Qual o prazo para a quitação depois do aceite definitivo?', 'R') == 'P'
    assert focus_clause('Quanto tempo tenho para formalizar o aceite definitivo depois do provisório?', 'R') == 'R'


def test_two_stage_receipt_can_redraft_each_verified_clause(monkeypatch):
    import torch

    from kuma_native import contract_conversation as service

    facts = extract_clause_fields([(
        '7.1. Os bens serão recebidos provisoriamente no ato da entrega.\n'
        '7.3. O recebimento definitivo ocorrerá após verificação da quantidade.',
        'public.pdf',
    )])
    monkeypatch.setattr(service, 'question_vector', lambda *_: torch.zeros(2))

    class Generator:
        def generate(self, prompt, limit):
            if '[T]' in prompt and '[R]' in prompt:
                return 'Um texto sem referências.'
            if '[T]' in prompt:
                return 'Na etapa provisória: [T].'
            return 'Na etapa definitiva: [R].'

    fallback = lambda _: torch.zeros(len(service.ROUTES))
    clause = lambda _: torch.tensor([0., 0., 0., 0., 0., 10., 0.])
    chat = service.ContractConversation(
        '', None, fallback, Generator(), evidence_parts=(facts, {}, []),
        clause_selector=clause, clause_generator=Generator(), retry_generation=True,
    )
    result = chat.answer('Como funcionam as duas etapas?')
    assert result['status'] == 'answered'
    assert set(result['evidence']) == {'T', 'R'}
    assert 'no ato da entrega' in result['answer']
    assert 'verificação da quantidade' in result['answer']

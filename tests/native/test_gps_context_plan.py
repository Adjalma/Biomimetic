import pytest

from kuma_native.gps_context_plan import ContextBudgetError, plan_gps_context


def count(instruction, user):
    return len(f'Instruções: {instruction}\nPergunta: {user}\nResposta:'.encode()) + 1


def test_context_plan_covers_unicode_source_and_reserves_every_output():
    text = ('Inspeção de válvulas em São Luís.\n' + '🔍'*1000 + '\n') * 5
    plan = plan_gps_context(instruction='Confira os fatos.', task='Audite a medição.', source='Seção 11',
                            text=text, context=4096, output_tokens=600, count=count)
    data = text.encode()
    end = 0
    for i, part in enumerate(plan, 1):
        assert part['start_byte'] == end
        end = part['end_byte']
        raw = data[part['start_byte']:end].decode()
        assert part['messages'][1]['content'] == f'Audite a medição.\nFonte Seção 11, trecho {i}.\n' + raw
        assert part['input_tokens'] + 600 <= 4096
    assert end == len(data) and len(plan) > 5


def test_context_plan_refuses_instructions_that_leave_too_little_space():
    with pytest.raises(ContextBudgetError, match='128 tokens'):
        plan_gps_context(instruction='x'*3900, task='Audite.', source='Seção 6', text='Uma seção de teste. ' * 30,
                         context=4096, output_tokens=100, count=count)

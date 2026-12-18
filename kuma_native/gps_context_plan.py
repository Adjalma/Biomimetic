"""Plan bounded calls over a long technical source without dropping its text."""

from collections.abc import Callable


class ContextBudgetError(ValueError):
    """The instructions and reserves leave insufficient room for evidence."""


def plan_gps_context(*, instruction: str, task: str, source: str, text: str, context: int,
                     output_tokens: int, count: Callable[[str, str], int]) -> list[dict]:
    """Cover one source in consecutive spans, with half-open UTF-8 offsets."""
    if not text.strip() or not instruction.strip() or not source.strip() or not task.strip():
        raise ValueError('A tarefa exige instrução, pergunta e uma fonte com conteúdo.')
    if not 1 <= output_tokens < context:
        raise ContextBudgetError('A reserva de resposta precisa ser menor que a janela.')

    evidence = text.encode('utf-8')
    parts = []
    offset = 0
    while offset < len(evidence):
        header = f'{task}\nFonte {source}, trecho {len(parts)+1}.\n'
        available = context - output_tokens - count(instruction, header)
        if available < 128 and len(evidence)-offset > available:
            raise ContextBudgetError('As instruções e a reserva deixam menos de 128 tokens para dividir a fonte.')
        if available < 4:
            raise ContextBudgetError('As instruções e a resposta reservada excedem o orçamento da chamada.')
        end = min(len(evidence), offset + available)
        if end < len(evidence):
            # Prefer a line break in the last quarter of the available span.
            boundary = evidence.rfind(b'\n', offset + 3 * available // 4, end)
            if boundary >= 0:
                end = boundary + 1
            else:
                while evidence[end] & 0xC0 == 0x80:
                    end -= 1
        fragment = evidence[offset:end].decode('utf-8')
        user = header + fragment
        parts.append({'start_byte': offset, 'end_byte': end, 'input_tokens': count(instruction, user),
                      'messages': [{'role': 'system', 'content': instruction}, {'role': 'user', 'content': user}]})
        offset = end
    return parts

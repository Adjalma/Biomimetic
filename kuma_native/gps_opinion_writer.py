"""Render bounded audit conclusions from checked evidence references."""
from contextlib import nullcontext

from .grounded_reply import render_reply

TOPICS = ('estrutura', 'quantitativos', 'checklist', 'riscos de mão de obra', 'coerência global')
ROUTES = tuple(range(len(TOPICS)))
RANK = 160
WORDING = (
    'A estrutura conferida está registrada em [E].',
    'A comparação das quantidades consta em [E].',
    'A evidência de aceite examinada consta em [E].',
    'A cláusula sobre o controle da equipe consta em [E].',
    'A coerência entre escopo e medição foi conferida em [E].',
)
BUDGET = max(len(text.encode('utf-8')) for text in WORDING) + 8


def opinion_prompt(route, family, status, layout=0):
    topic = TOPICS[route]
    if layout == 1:
        return f'Revisão de {family}.\nTema: {topic}.\nResultado: {status}. Fonte: [E]. Redija.\nResposta:'
    return f'Parecer de {family}.\nConferência de {topic}: {status}.\nEvidência: [E]. Explique em uma frase.\nResposta:'


def generate_opinions(runtime, writer, prompts, routes):
    with runtime.lock, runtime.model.active('writer'):
        model = runtime.model
        normal = model.norm
        try:
            if writer is not None:
                model.norm = writer
            activation = writer.activate_batch(routes) if writer is not None else nullcontext()
            with activation:
                return model.generate_many(prompts, BUDGET, valid_utf8=True)
        finally:
            model.norm = normal


def checked_opinion(route, raw, evidence):
    if raw.strip() != WORDING[route]:
        return None
    return render_reply(raw, {'E': evidence})

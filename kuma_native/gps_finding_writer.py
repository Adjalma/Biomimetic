"""Render verified quantity discrepancies through an optional experimental writer."""

from .grounded_reply import render_reply


QUANTITY_WORDING = 'A ET prevê [E]. A PPU indica [P]. A diferença é de [D].'


def quantity_explanation(runtime, writer, calculation, family):
    facts = {'E': calculation['et'], 'P': calculation['ppu'], 'D': calculation['difference']}
    prompt = (f'Parecer de {family}. Achado confirmado: divergência de quantidade.\n'
              'Evidências: [E], [P], [D]. Explique o achado.\nResposta:')
    with runtime.lock, runtime.model.active('writer'):
        normal = runtime.model.norm
        runtime.model.norm = writer
        try:
            with writer.activate(0):
                raw, ended = runtime.model.complete(prompt, 78, valid_utf8=True)
        finally:
            runtime.model.norm = normal
    if ended and raw.strip() == QUANTITY_WORDING:
        return render_reply(raw, facts)
    return None

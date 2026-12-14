"""Protect quantified ET/PPU statements while a procedural writer drafts the prose."""
from dataclasses import dataclass

from .grounded_reply import render_reply
from .verified_quantities import quantity_label, read_quantity


WORDING = {
    0: ('Mantenha [Q] no item [I]. Use [C] para comprovar a medição.',
        'O item [I] deve continuar com [Q]. Registre a medição com [C].'),
    1: ('Confirme a quantidade do item [I] na ET. A PPU registra [P] sem confirmação.',
        'O registro de [P] para o item [I] ainda precisa de confirmação na ET.'),
    3: ('O item [I] está duplicado. Preserve uma linha com [Q] e retire a repetição.',
        'Retire a duplicidade do item [I]. Mantenha uma única linha com [Q].'),
    7: ('A ET confirma [E] para o item [I] e a PPU registra [P]. Corrija o quantitativo.',
        'Ajuste o item [I] na PPU de [P] para [E], conforme a ET.'),
}

CUES = {
    0: 'O quantitativo [Q] foi confirmado e o aceite exige [C]',
    1: 'A PPU informa [P], mas o quantitativo oficial da ET está ausente',
    3: 'Foram encontradas duas linhas para o mesmo item com o quantitativo [Q]',
    7: 'A fonte original informa [E] e a planilha registra [P], em desacordo',
}

GROUP = {None: 0, 'quantity_unconfirmed': 1, 'duplicate_item': 3, 'quantity_conflict': 7}


@dataclass(frozen=True)
class EvidenceNote:
    group: int
    prompt: str
    values: dict[str, str]


def _amount(row, number_format):
    unit = ' '.join(str(row.get('unit') or '').split())
    reading = read_quantity(row.get('quantity'), number_format)
    if not unit or reading.value is None:
        return None
    return quantity_label(reading.value, unit)


def evidence_note(plan, source, proposal, *, formats):
    """Bind quantities and evidence for one verified, unambiguous technical action."""
    group = GROUP.get(plan.code)
    if group is None or plan.related_findings or source is None or proposal is None:
        return None
    values = {'I': plan.item}
    if group in (0, 3, 7):
        values['E' if group == 7 else 'Q'] = _amount(source, formats[0])
    if group in (1, 7):
        values['P'] = _amount(proposal, formats[1])
    if group == 0:
        values['C'] = ' '.join(str(source.get('acceptance') or '').split())
    if not all(values.values()):
        return None
    service = ' '.join(source['service'].split())[:96]
    cue = CUES[group]
    if group == 1 and read_quantity(source.get('quantity'), formats[0]).status != 'missing':
        cue = 'A PPU informa [P], mas a ET ainda exige confirmação do quantitativo'
    prompt = (f'Revisão de uma PPU de {service}.\n{cue} no item [I].\n'
              'Oriente a equipe com os dados das fontes.\nResposta:')
    return EvidenceNote(group, prompt, values)


def accept_evidence_note(note, draft):
    raw = draft.strip()
    if raw.casefold() not in {wording.casefold() for wording in WORDING[note.group]}:
        return None
    return render_reply(raw, note.values)

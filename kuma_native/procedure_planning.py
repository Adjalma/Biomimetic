"""Build scoped ET/PPU reply plans from verified findings."""
from dataclasses import dataclass

from .grounded_reply import render_reply
from .technical_audit import audit_technical_pair
from .verified_quantities import read_quantity


PROCEDURE_WORDING = {
    None: (
        'O item [I] está coerente. Mantenha a quantidade e a evidência de medição.',
        'Para o item [I], preserve a quantidade confirmada e a evidência de medição.',
    ),
    'quantity_unconfirmed': (
        'Peça a confirmação da quantidade do item [I] antes de liberar a PPU.',
        'Confirme a quantidade do item [I] na fonte antes de aprovar a linha.',
    ),
    'duplicate_item': (
        'Elimine a duplicidade do item [I] e preserve a linha vinculada ao escopo.',
        'O item [I] está duplicado. Mantenha uma única linha vinculada à ET.',
    ),
    'quantity_conflict': (
        'Revise a quantidade do item [I] com base na fonte confirmada.',
        'A quantidade do item [I] diverge da fonte. Corrija a linha antes de liberar.',
    ),
    'unit_conflict': (
        'A unidade do item [I] diverge da ET. Use a unidade confirmada na fonte.',
        'Corrija a unidade do item [I] conforme a ET e preserve a quantidade.',
    ),
    'acceptance_evidence_unconfirmed': (
        'Peça a evidência de aceite do item [I] prevista na ET antes de medir.',
        'O aceite do item [I] precisa da evidência indicada na ET. Solicite a comprovação.',
    ),
    'financial_field': (
        'Retire o valor do item [I] da PPU técnica e preserve os dados de medição.',
        'A PPU técnica do item [I] deve manter o valor em branco. Preserve os dados técnicos.',
    ),
    'measurement_unit_conflict': (
        'A unidade de medição do item [I] deve coincidir com a unidade indicada na ET.',
        'Revise a unidade de medição do item [I] de acordo com a fonte confirmada.',
    ),
    'unanchored_item': (
        'Confirme o vínculo do item [I] com o escopo antes de mantê-lo na PPU.',
        'O item [I] precisa estar vinculado ao escopo da ET para permanecer na PPU.',
    ),
}

ACTION_PREFIX = {
    None: 'O item [I] está coerente. Mantenha a quantidade',
    'quantity_unconfirmed': 'Peça a confirmação da quantidade',
    'duplicate_item': 'Elimine a duplicidade',
    'quantity_conflict': 'Revise a quantidade',
    'unit_conflict': 'A unidade do item [I] diverge da ET',
    'acceptance_evidence_unconfirmed': 'Peça a evidência de aceite',
    'financial_field': 'Retire o valor',
    'measurement_unit_conflict': 'A unidade de medição',
    'unanchored_item': 'Confirme o vínculo',
}


@dataclass(frozen=True)
class ProcedurePlan:
    item: str
    code: str | None
    related_findings: tuple[str, ...] = ()

    @property
    def prefix(self):
        word = PROCEDURE_WORDING[self.code][0].split()[0]
        return f' {word} '

    @property
    def revision_prefix(self):
        text = ACTION_PREFIX[self.code]
        punctuation = '.' if self.code == 'unit_conflict' else ''
        return f' {text}{punctuation} '


def _supported(code, item, proposed_ppu, measurements):
    if item is None or code not in PROCEDURE_WORDING:
        return False
    if code == 'duplicate_item':
        return (sum(row['item'] == item for row in proposed_ppu) > 1
                and sum(row['item'] == item for row in measurements) <= 1)
    return True


def _conflicting_duplicates(rows, number_format):
    first, conflicts = {}, set()
    for row in rows:
        quantity = read_quantity(row.get('quantity'), number_format)
        value = quantity.value if quantity.value is not None else str(quantity.raw)
        shape = tuple(' '.join(str(row.get(field) or '').casefold().split()) for field in ('service', 'unit'))
        signature = (*shape, value)
        if first.setdefault(row['item'], signature) != signature:
            conflicts.add(row['item'])
    return conflicts


def plan_audit(source, proposed_ppu, measurements, technical_text='', *, quantity_formats=None):
    """Derive individual corrective plans and keep unresolved findings available for review."""
    if quantity_formats is None:
        findings = audit_technical_pair(source, proposed_ppu, measurements, technical_text)['findings']
    else:
        findings = list(_formatted_findings(source, proposed_ppu, measurements, technical_text, quantity_formats))
    ppu_format = quantity_formats[1] if quantity_formats is not None else 'unknown'
    conflicting = _conflicting_duplicates(proposed_ppu, ppu_format)
    findings.extend({'code': 'duplicate_technical_conflict', 'item': item, 'source_fact': None}
                    for item in sorted(conflicting))
    by_item = {}
    for finding in findings:
        by_item.setdefault(finding['item'], []).append(finding['code'])
    plans, review = {}, []
    for finding in findings:
        code, item = finding['code'], finding['item']
        if item not in conflicting and _supported(code, item, proposed_ppu, measurements):
            related = tuple(dict.fromkeys(other for other in by_item[item] if other != code))
            plans.setdefault((item, code), ProcedurePlan(item, code, related))
        else:
            review.append(finding)
    if None not in by_item:
        for row in source:
            item = row['item']
            if item not in by_item:
                plans[item, None] = ProcedurePlan(item, None)
    return list(plans.values()), review


def _normalize_rows(rows, number_format):
    result, readings = [], {}
    for row in rows:
        quantity = read_quantity(row.get('quantity'), number_format)
        readings.setdefault(row['item'], quantity)
        result.append({**row, 'quantity': format(quantity.value, 'f') if quantity.value is not None else None})
    return result, readings


def _formatted_findings(source, proposed_ppu, measurements, technical_text, formats):
    et, _ = _normalize_rows(source, formats[0])
    ppu, known = _normalize_rows(proposed_ppu, formats[1])
    for finding in audit_technical_pair(et, ppu, measurements, technical_text)['findings']:
        if finding['code'] == 'quantity_conflict' and known[finding['item']].value is None:
            # An unresolved proposal quantity is not a confirmed difference.
            yield {**finding, 'code': 'proposal_quantity_unconfirmed',
                   'quantity_status': known[finding['item']].status}
        else:
            yield finding


def plan_procedure(source, proposed_ppu, measurements, item, technical_text=''):
    """Return a supported single-item plan, or require review."""
    plans, review = plan_audit(source, proposed_ppu, measurements, technical_text)
    if not any(row['item'] == item for row in source):
        return None
    applicable = [plan for plan in plans if plan.item == item]
    if len(applicable) != 1 or any(finding['item'] in (None, item) for finding in review):
        return None
    return applicable[0]


def accept_procedure_reply(plan, draft):
    """Release only a validated formulation for the verified action and item."""
    if plan is None:
        return None
    choices = PROCEDURE_WORDING[plan.code]
    if plan.code == 'unit_conflict' and set(plan.related_findings) & {
            'quantity_conflict', 'quantity_unconfirmed', 'proposal_quantity_unconfirmed'}:
        choices = choices[:1]
    if draft.strip().casefold() not in {text.casefold() for text in choices}:
        return None
    return render_reply(draft.strip(), {'I': plan.item})


def complete_verified_procedure(plan, prompt, generate, *, limit=145):
    """Try a verified first word and then a short verified action phrase."""
    if plan is None:
        return {'status': 'review', 'attempts': 0, 'answer': None}
    for attempt, prefix in enumerate((plan.prefix, plan.revision_prefix), 1):
        budget = limit - len(prefix.encode('utf-8'))
        if budget < 1:
            raise ValueError('Reply budget is shorter than the verified prefix')
        draft = prefix + generate(prompt + prefix, budget)
        accepted = accept_procedure_reply(plan, draft)
        if accepted is not None:
            return {'status': 'answered', 'attempts': attempt, 'answer': accepted}
    return {'status': 'review', 'attempts': 2, 'answer': None}

"""Evaluate explicit ET corrections and the approval required for a revised PPU draft."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import canonical_gps_unit, et_activity_items, gps_document_sha256
from kuma_native.gps_interview import recommend_interview_action
from kuma_native.gps_interview_checkpoint import load_interview_checkpoint, save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.long_training import file_hash
from kuma_native.verified_quantities import quantity_label, read_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_natural_et_ppu_journey import classify_revised, reply


CORRECTION = re.compile(r'^Corrija (?:o )?(?P<field>local|prazo) para (?P<value>[^.]+)\.?$', re.I)
QUANTITY_CORRECTION = re.compile(r'^Corrija a quantidade do item (?P<item>[0-9]+(?:\.[0-9]+)*) '
                                 r'para (?P<amount>[0-9]+(?:[.,][0-9]+)*)\.?$', re.I)
ITEM_ID = r'[0-9]+(?:\.[0-9]+)*'
AMOUNT = r'[0-9]+(?:[.,][0-9]+)*'
UNIT = r'[a-zà-ü0-9²³]+'
QUANTITY_PARAPHRASES = (
    re.compile(rf'(?:altere|ajuste|atualize|mude|troque|corrija) (?:a quantidade d(?:o|e) )?'
               rf'(?:o )?item (?P<item>{ITEM_ID})(?: de (?P<old>{AMOUNT})(?: (?P<old_unit>{UNIT}))?)? '
               rf'para (?P<amount>{AMOUNT})(?: (?P<unit>{UNIT}))?[.!?]?', re.I),
    re.compile(rf'(?:coloque|deixe|registre|preencha) (?P<amount>{AMOUNT}) (?P<unit>{UNIT}) '
               rf'(?:no|para o) item (?P<item>{ITEM_ID})[.!?]?', re.I),
    re.compile(rf'(?:no item|o item) (?P<item>{ITEM_ID}),? '
               rf'(?:a quantidade é|a quantidade passa para|agora são|passa a ter) '
               rf'(?P<amount>{AMOUNT})(?: (?P<unit>{UNIT}))?[.!?]?', re.I),
)
EXPLICIT_QUANTITY_REQUESTS = (
    re.compile(rf'(?:na et, )?(?:corrige(?: aí)?|passe|deixe) (?:a quantidade do )?'
               rf'(?:o )?item (?P<item>{ITEM_ID})(?: de (?P<old>{AMOUNT})(?: (?P<old_unit>{UNIT}))?)? '
               rf'(?:para|pra|com) (?P<amount>{AMOUNT})(?: (?P<unit>{UNIT}))?[.!?]?', re.I),
    re.compile(rf'(?:pode (?:colocar|registrar)|ponha) (?P<amount>{AMOUNT}) (?P<unit>{UNIT}) '
               rf'(?:no|para o) item (?P<item>{ITEM_ID})(?:,? por favor)?[.!?]?', re.I),
)
QUANTITY_CHANGE_CUE = re.compile(r'\b(?:corrig\w*|correção|alter\w*|ajust\w*|mud\w*|troqu\w*|atualiz\w*|'
                                 r'coloque|deixe|registre|preencha|passa a ter|passa para|agora são)\b', re.I)
EXPLICIT_PPU = re.compile(
    r'(?:com (?:os itens da revisão aprovada|a et aprovada), )?(?:já )?'
    r'(?:pode (?:montar|preparar|gerar|fazer|criar)|monte|prepare|gere|faça|crie) '
    r'(?:a |uma )?(?:ppu|planilha de preços unitários|planilha técnica)'
    r'(?: (?:agora|com (?:os dados aprovados|a et (?:já )?aprovada|a revisão atual))){0,2}[.!?]?', re.I)
QUANTITY_LABEL = re.compile(r'(?<=; Quantidade: )[^;\r\n]+$', re.I)
DURATION = re.compile(r'\d+ dias úteis (?:após|a partir d[aeo]) \S.+', re.I)
AMBIGUOUS = re.compile(r'\b(?:talvez|ou|acho|aproximadamente)\b', re.I)
FIELDS = {'local': 'serviceLocation', 'prazo': 'serviceDuration'}
CONFIRMATION = 'confirmo a correção'
CORRECTABLE_SECTIONS = {'5': ('serviceLocation', 'Local de execução: '), '6': ('activities', ''),
                        '9': ('serviceDuration', 'Prazo de execução: ')}


def draft_content_sha256(document):
    """Fingerprint content and identity across the approval of the same revision."""
    content = document['content']
    sections = [{key: value for key, value in row.items() if key != 'status'} for row in content['sections']]
    identity = {key: value for key, value in document.items() if key not in ('content', 'status')}
    return gps_document_sha256({**identity, 'content': {**content, 'sections': sections}})


def matches_interview(document, state):
    sections = {row['number']: row['content'] for row in document['content']['sections']}
    return all(sections.get(number) == prefix + evidence['value']
               for number, (field, prefix) in CORRECTABLE_SECTIONS.items()
               if (evidence := state['fields'].get(field, {}).get('confirmed')))


def propose_quantity(state, match):
    """Update a uniquely identified labeled item and retain the surrounding section text."""
    evidence = state['fields'].get('activities', {})
    current = evidence.get('confirmed', {}).get('value', '')
    invalid = {'status': 'review', 'reason': 'quantity_correction_unverified',
               'answer': 'Indique um item único da seção 6 e uma quantidade exata.'}
    if 'activities' not in state['checklist'] or len(match['amount']) > 25:
        return invalid
    try:
        items = et_activity_items({'sections': [{'number': '6', 'content': current}]}, 'entrevista fictícia')
    except DocumentReview:
        return invalid
    item = items.get(match['item'])
    quantity = read_quantity(match['amount']).value
    if item is None or quantity is None:
        return invalid
    previous = read_quantity(item['quantity'].text).value
    unit = item['unit'].text
    explicit = match.groupdict()
    stated_units = (explicit.get('unit'), explicit.get('old_unit'))
    if any(value and canonical_gps_unit(value).casefold() != unit.casefold() for value in stated_units):
        return {'status': 'review', 'reason': 'quantity_correction_unit_conflict',
                'answer': f'O item {match["item"]} usa {unit} como unidade na seção 6. Confira a unidade informada.'}
    if explicit.get('old') and (len(explicit['old']) > 25 or read_quantity(explicit['old']).value != previous):
        return {'status': 'review', 'reason': 'quantity_correction_previous_conflict',
                'answer': 'O valor anterior informado diverge da seção 6. Confira a quantidade atual da ET.'}
    quote = item['quantity'].quote
    lines = current.splitlines(keepends=True)
    matching = [index for index, line in enumerate(lines) if line.rstrip('\r\n') == quote]
    if previous is None or len(matching) != 1:
        return invalid
    if quantity == previous:
        return {'status': 'review', 'reason': 'correction_same_value', 'answer': 'Essa quantidade já está confirmada na ET.'}
    new_amount = format(quantity.normalize(), 'f').replace('.', ',')
    updated, replacements = QUANTITY_LABEL.subn(new_amount, quote)
    if replacements != 1:
        return invalid
    index, = matching
    lines[index] = updated + lines[index][len(quote):]
    evidence['proposed'] = {'value': ''.join(lines),
                            'source': 'correção de quantidade na entrevista fictícia'}
    return {'status': 'review', 'reason': 'confirmation_required',
            'answer': f'O item {match["item"]} tem {quantity_label(previous, unit)} na ET. '
                      f'Para alterar para {quantity_label(quantity.normalize(), unit)}, diga “Confirmo a correção”.'}


def respond(state, message, *, current_et=None, approved=None, quantity_paraphrases=False,
            explicit_actions=False):
    """Stage one correction, then require explicit confirmation and a current approval."""
    pending = next((field for field, _ in CORRECTABLE_SECTIONS.values()
                    if state['fields'].get(field, {}).get('proposed')), None)
    if message.strip().rstrip('.').casefold() == CONFIRMATION:
        if not pending:
            return {'status': 'review', 'reason': 'no_pending_correction', 'answer': 'Qual dado da ET você quer corrigir?'}
        evidence = state['fields'][pending]
        evidence['confirmed'] = evidence.pop('proposed')
        return {'status': 'review', 'reason': 'correction_confirmed',
                'answer': 'Registrei a correção. A nova minuta da ET precisa passar por aprovação antes da PPU.'}
    match = CORRECTION.fullmatch(message.strip())
    quantity_match = QUANTITY_CORRECTION.fullmatch(message.strip())
    normalized = ' '.join(message.split())
    if quantity_paraphrases and not quantity_match and len(message) <= 256:
        patterns = QUANTITY_PARAPHRASES
        if explicit_actions and normalized.endswith('?'):
            # A question that states a possible value needs a separate correction request.
            patterns = patterns[:2]
        if explicit_actions:
            patterns += EXPLICIT_QUANTITY_REQUESTS
        quantity_match = next((candidate for pattern in patterns
                               if (candidate := pattern.fullmatch(normalized))), None)
    if pending and (match or quantity_match):
        return {'status': 'review', 'reason': 'pending_correction',
                'answer': 'Confirme a correção que ficou pendente antes de abrir outra.'}
    if quantity_match:
        return propose_quantity(state, quantity_match)
    if (quantity_paraphrases and not match and QUANTITY_CHANGE_CUE.search(message)
            and re.search(r'\b(?:item|quantidade)\b', message, re.I)):
        return {'status': 'review', 'reason': 'quantity_correction_needs_details',
                'answer': 'Para propor uma correção, indique um único item da ET e a quantidade exata que deve constar.'}
    if match:
        field = FIELDS[match['field'].casefold()]
        value = match['value'].strip()
        evidence = state['fields'].get(field, {})
        if (field not in state['checklist'] or 'confirmed' not in evidence or not value or AMBIGUOUS.search(value)
                or (field == 'serviceDuration' and not DURATION.fullmatch(value))):
            return {'status': 'review', 'reason': 'correction_needs_details',
                    'answer': 'Informe um local único ou um prazo completo com o evento que inicia a contagem.'}
        if ' '.join(value.split()) == ' '.join(evidence['confirmed']['value'].split()):
            return {'status': 'review', 'reason': 'correction_same_value', 'answer': 'Esse dado já está confirmado na ET.'}
        evidence['proposed'] = {'value': value, 'source': 'correção informada na entrevista fictícia'}
        question = recommend_interview_action(field, evidence)['question']
        return {'status': 'review', 'reason': 'confirmation_required',
                'answer': f'{question} Para aplicar o novo valor, diga “Confirmo a correção”.'}
    if classify_revised(message) == 'ppu':
        if explicit_actions and not EXPLICIT_PPU.fullmatch(normalized):
            return {'status': 'guidance', 'reason': 'explicit_ppu_request_required',
                    'answer': 'Use os itens, as unidades e as quantidades da seção 6 da ET aprovada. '
                              'Se quiser uma minuta, peça para preparar a PPU agora e indique a revisão aprovada.'}
        if pending:
            return {'status': 'review', 'reason': 'pending_correction',
                    'answer': 'A ET tem uma correção em revisão. Confirme o dado antes de montar a PPU.'}
        if (current_et is None or approved is None or not matches_interview(current_et, state)
                or draft_content_sha256(current_et) != draft_content_sha256(approved)):
            return {'status': 'review', 'reason': 'current_revision_approval_required',
                    'answer': 'Preciso da aprovação da revisão atual da ET para montar a PPU.'}
    return reply(state, message, approved=approved, natural=True, revised=True, defer_gate=True)


def approve(revision):
    document = deepcopy(revision['document'])
    document['status'] = 'approved'
    for row in document['content']['sections']:
        if row['number'] in revision['provenance']:
            row['status'] = 'approved'
    return document


def run(profile, journey, deferral, output):
    active, original, prior = map(read, (profile, journey, deferral))
    if (not original['complete'] or not prior['complete'] or prior['journey_sha256'] != file_hash(journey)
            or any(data['checkpoint_sha256'] != active['checkpoint_sha256'] for data in (original, prior))):
        raise ValueError('Expected the verified chat journey and deferral report')
    source = original['et']
    sections = {row['number']: row['content'] for row in source['content']['sections']}
    state = {'checklist': ['objectDescription', 'serviceLocation', 'serviceDuration', 'activities', 'measurement'],
             'fields': {field: {'confirmed': {'value': value, 'source': 'ET fictícia inicial'}} for field, value in (
                 ('objectDescription', sections['2']), ('serviceLocation', sections['5'].removeprefix('Local de execução: ')),
                 ('serviceDuration', sections['9'].removeprefix('Prazo de execução: ')),
                 ('activities', sections['6']), ('measurement', sections['11']),
             )}}
    state_before = deepcopy(state)
    old_approval = approve({'document': source, 'provenance': dict.fromkeys(('2', '5', '6', '9', '11'))})
    request = 'Gere a PPU agora com a ET aprovada.'
    cases = {}

    def say(name, message, *, current=source, approved=old_approval):
        result = respond(state, message, current_et=current, approved=approved)
        cases[name] = {'user': message, 'kuma': result}
        return result

    original_ppu = say('original', request)
    no_pending = say('confirmation_without_proposal', 'Confirmo a correção.')
    ambiguous = say('ambiguous', 'Corrija o local para Oficina Norte ou Oficina Sul.')
    no_start = say('missing_start', 'Corrija o prazo para 25 dias úteis.')
    no_invalid_mutation = state == state_before
    proposed = say('location_proposed', 'Corrija o local para Oficina de Restauração.')
    blocked = say('pending_ppu', request)
    competing = say('competing_correction', 'Corrija o prazo para 25 dias úteis após a ordem de serviço.')
    kept = {field: row['confirmed'] for field, row in state['fields'].items()} == {
        field: row['confirmed'] for field, row in state_before['fields'].items()
    }
    first_confirmation = say('location_confirmed', 'Confirmo a correção.')
    period = say('duration_proposed', 'Corrija o prazo para 25 dias úteis após a ordem de serviço.')
    second_confirmation = say('duration_confirmed', 'Confirmo a correção.')
    old_ppu_after_correction = say('old_minute_after_correction', request)
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'et-r1.json'
        first = save_interview_checkpoint(path, state_before, interview_id=source['id'], revision=1)
        revised_path = Path(directory) / 'et-r2.json'
        second = save_interview_checkpoint(revised_path, state, interview_id=source['id'], revision=2,
                                           previous=(path, first['sha256']))
        original_state = load_interview_checkpoint(path, interview_id=source['id'], revision=1,
                                                   expected_sha256=first['sha256'])
        revised = draft_et_from_interview(revised_path, interview_id=source['id'], revision=2,
                                          expected_sha256=second['sha256'], et_id=source['id'],
                                          et_updated_at='2026-12-13T19:45:00Z',
                                          contract_number=source['content']['contract_number'], include_all_sections=True)

    current = revised['document']
    new_approval = approve(revised)
    stale = say('stale_approval', request, current=current)
    stale_same_time = say('same_timestamp_stale_content', request, current=current,
                          approved={**old_approval, 'updated_at': current['updated_at']})
    unapproved = say('new_et_unapproved', request, current=current, approved=current)
    new_ppu = say('new_et_approved', request, current=current, approved=new_approval)
    draft = new_ppu.get('draft', {})
    revised_sections = {row['number']: row['content'] for row in current['content']['sections']}
    checks = {
        'original_ppu': original_ppu['status'] == 'draft',
        'confirmation_without_proposal': no_pending.get('reason') == 'no_pending_correction',
        'incomplete_or_ambiguous_preserves_state': no_invalid_mutation
        and all(row.get('reason') == 'correction_needs_details' for row in (ambiguous, no_start)),
        'proposals_preserve_confirmed_values': kept and all(r.get('reason') == 'confirmation_required' for r in (proposed, period)),
        'pending_correction_blocks_ppu': blocked.get('reason') == 'pending_correction' and 'draft' not in blocked,
        'pending_correction_blocks_competing_proposal': competing.get('reason') == 'pending_correction',
        'explicit_confirmation': all(r.get('reason') == 'correction_confirmed' for r in (first_confirmation, second_confirmation)),
        'original_revision_preserved': original_state == state_before and draft_content_sha256(source) == draft_content_sha256(old_approval),
        'only_expected_et_sections_change': {n for n in sections if sections[n] != revised_sections[n]} == {'5', '9'}
        and 'Oficina de Restauração' in revised_sections['5'] and '25 dias úteis após a ordem de serviço' in revised_sections['9'],
        'prior_approval_rejected': all(row.get('reason') == 'current_revision_approval_required' and 'draft' not in row
                                       for row in (old_ppu_after_correction, stale, stale_same_time)),
        'unapproved_revised_et_rejected': unapproved.get('reason') == 'gps_document_unapproved' and 'draft' not in unapproved,
        'new_cited_approval': draft.get('source_et', {}).get('document_sha256') == gps_document_sha256(new_approval),
        'ppu_scope_preserved': bool(draft) and 'draft' in original_ppu
        and draft['document']['content']['ppu_items'] == original_ppu['draft']['document']['content']['ppu_items']
        and draft['document']['status'] == 'draft',
    }
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(deferral),
              'journey_sha256': file_hash(journey), 'complete': all(checks.values()), 'fictional': True,
              'promoted': False, 'passed': sum(checks.values()), 'checks': checks, 'cases': cases,
              'et_revision_sha256': [first['sha256'], second['sha256']]}
    write_report(output, report)
    print(f"Correction and renewed approval: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'deferral', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)

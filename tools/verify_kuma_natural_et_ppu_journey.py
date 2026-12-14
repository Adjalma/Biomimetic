"""Replay a fictional ET-to-PPU dialogue using the existing pilot components."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_interview import next_interview_question
from kuma_native.gps_interview_checkpoint import save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


DRAFT_REQUEST = re.compile(r'\b(?:montar|criar|preparar|elaborar|gerar|fazer|começar)\s+(?:uma?\s+|a\s+)?'
                           r'(?P<document>et|especificação técnica|ppu)\b', re.I)
ANSWER = {
    'serviceLocation': re.compile(r'^\s*(?:o serviço será|vamos executar|a execução será) (?:n[oa]|em) (?P<value>[^.]+)\.?$', re.I),
    'serviceDuration': re.compile(r'^\s*(?:o prazo é|o serviço dura|são) (?P<value>\d+ dias úteis (?:após|a partir d[aeo]) [^.]+)\.?$', re.I),
}
ET_NAME = r'\b(?:et|especificação técnica|especificação)\b'
PPU_NAME = r'\b(?:ppu|planilha (?:de preços unitários|técnica))\b'
GUIDANCE = re.compile(r'\b(?:o que (?:é|vai|entra|deve constar)|como funciona|qual (?:a|é a) diferença|'
                      r'quais (?:são|campos)|só (?:quero|preciso) (?:entender|saber)|me explica|explique)\b', re.I)
PROHIBITION = re.compile(r'\b(?:não (?:gere|monte|crie|prepare|faça|quero (?:gerar|montar|fazer))|'
                         r'sem (?:gerar|montar|criar|preparar|fazer))\b', re.I)
REQUEST = re.compile(r'\b(?:montar|monte|criar|crie|preparar|prepare|elaborar|elabore|'
                     r'gerar|gere|fazer|faça|começar|me ajuda|me ajude|preciso|quero)\b', re.I)
UNCERTAIN = re.compile(r'\b(?:talvez|estou pensando|se fosse|quem sabe)\b', re.I)
PROCEDURE_QUESTION = re.compile(r'\b(?:como (?:faço|posso|devo|se faz)|em que momento|quando (?:posso|consigo)|'
                                r'me ensin\w*|tirar uma dúvida|tira uma dúvida|liste os campos|passo a passo|'
                                r'só (?:para|pra) (?:entender|saber))\b', re.I)
DEFER = re.compile(r'\b(?:não (?:é para|precisa|vamos|deve|inicie|comece)|evite|adi[ae]r?|'
                   r'deix[ae] (?:para|pra) depois|por enquanto|mais tarde)\b', re.I)
DIRECT_REQUEST = re.compile(r'\b(?:desenvolver|dar início|abrir|preencher|tirar|redigir|rascunhar|'
                             r'minuta d[aeo]|organize|inicie|escreva|preencha|rascunhe)\b', re.I)
PENDING_AUTHORIZATION = re.compile(
    r'\b(?:só|somente|apenas)\s+(?:depois que|quando|após)\b|'
    r'\b(?:depois que|quando|assim que)\s+(?:eu|a gente|nós|o responsável|a fiscalização)\s+'
    r'(?:avis\w*|confirm\w*|autoriz\w*|liber\w*|aprov\w*|ped\w*)\b|'
    r'\b(?:depois d[oa]|após)\s+(?:meu aviso|minha confirmação|minha autorização|meu retorno|'
    r'a confirmação|o aviso|a autorização)\b|'
    r'\b(?:aguarde|espere)\b[^.!?]{0,60}\b(?:aviso|confirmação|autorização|retorno|sinal)\b', re.I)
STAMP = '2026-12-13T19:00:00Z'


def classify(message):
    focus = message.strip()
    if not focus or len(focus.encode()) > 512:
        return 'clarify'
    docs = [('et', m.start()) for m in re.finditer(ET_NAME, focus, re.I)]
    docs.extend(('ppu', m.start()) for m in re.finditer(PPU_NAME, focus, re.I))
    if not docs:
        return 'none'
    if GUIDANCE.search(focus) or PROHIBITION.search(focus):
        return 'guidance'
    if UNCERTAIN.search(focus) or not REQUEST.search(focus):
        return 'clarify'
    return min(docs, key=lambda row: row[1])[0]


def classify_revised(message):
    route = classify(message)
    if route == 'none' or route == 'guidance':
        return route
    if PROCEDURE_QUESTION.search(message) or DEFER.search(message):
        return 'guidance'
    if route == 'clarify' and not UNCERTAIN.search(message) and DIRECT_REQUEST.search(message):
        targets = [('et', match.start()) for match in re.finditer(ET_NAME, message, re.I)]
        targets.extend(('ppu', match.start()) for match in re.finditer(PPU_NAME, message, re.I))
        if targets:
            return min(targets, key=lambda row: row[1])[0]
    return route


def reply(state, message, *, approved=None, natural=False, revised=False, defer_gate=False):
    next_action = next_interview_question(state['fields'], state['checklist'])['action']
    request = DRAFT_REQUEST.search(message)
    intent = (classify_revised(message) if revised else classify(message)) if natural else (
        'ppu' if request and request['document'].casefold() == 'ppu' else 'et' if request else 'none'
    )
    if defer_gate and intent in ('et', 'ppu', 'guidance', 'clarify') and PENDING_AUTHORIZATION.search(message):
        return {'status': 'review', 'reason': 'awaiting_explicit_request',
                'answer': 'Vou aguardar sua confirmação. Quando quiser prosseguir, peça para montar a minuta.'}
    if intent == 'guidance':
        return {'status': 'guidance', 'answer': 'A ET reúne o escopo, o prazo, os locais e os critérios técnicos. '
                'A minuta da PPU usa os itens, unidades e quantidades da seção 6 da ET aprovada.'}
    if intent == 'clarify':
        return {'status': 'review', 'reason': 'intent_uncertain',
                'answer': 'Você quer orientação sobre o processo ou iniciar a elaboração de uma minuta?'}
    if intent == 'ppu':
        if approved is None:
            return {'status': 'review', 'reason': 'gps_document_unapproved',
                    'answer': 'Primeiro precisamos aprovar a ET. Depois monto a minuta da PPU com os itens da seção 6.'}
        version = {'expected_id': approved['id'], 'expected_updated_at': approved['updated_at'],
                   'expected_document_sha256': gps_document_sha256(approved), 'source': 'ET fictícia aprovada'}
        try:
            draft = draft_gps_ppu(approved, et_version=version, ppu_id='ppu-chat-ficticia', ppu_updated_at=STAMP)
        except DocumentReview as error:
            return {'status': 'review', 'reason': str(error), 'answer': 'Preciso conferir a revisão da ET para preparar a PPU.'}
        items = draft['document']['content']['ppu_items']
        summary = ', '.join(f"item {row['itemNumber']} com {row['quantity']} {row['unit']}" for row in items)
        return {'status': 'draft', 'answer': f'Preparei a minuta da PPU com {summary}, conforme a seção 6 da ET aprovada.',
                'draft': draft}
    if intent == 'et':
        if 'field' not in next_action:
            return {'status': 'ready_for_review', 'answer': 'A ET está pronta para revisão.'}
        return {'status': 'interview', 'answer': 'Vamos montar a ET primeiro. ' + next_action['question'],
                'focus': next_action['field']}
    field = next_action.get('field')
    pattern = ANSWER.get(field)
    matched = pattern.fullmatch(message) if pattern else None
    if matched and (not natural or not re.search(r'\b(?:talvez|acho|ou|aproximadamente|em torno de)\b', message, re.I)):
        state['fields'].setdefault(field, {})['confirmed'] = {'value': matched['value'], 'source': 'resposta na entrevista fictícia'}
        following = next_interview_question(state['fields'], state['checklist'])['action']
        return {'status': 'interview' if 'field' in following else 'ready_for_review',
                'answer': following.get('question', 'A ET está pronta para revisão. Confirme a aprovação antes de montar a PPU.'),
                'focus': following.get('field')}
    return {'status': 'review', 'answer': next_action.get('question', 'Indique a próxima etapa.')}


def run(profile, source, output):
    active, previous = read(profile), read(source)
    if not previous['complete'] or previous['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the verified interview-to-PPU journey')
    state = {'checklist': ['objectDescription', 'serviceLocation', 'serviceDuration', 'activities', 'measurement'],
             'fields': {'objectDescription': {'confirmed': {'value': 'Conferir as caixas do acervo fictício', 'source': 'ata atual'}},
                        'serviceDuration': {'historical': {'value': '90 dias corridos', 'source': 'contrato encerrado fictício'}},
                        'activities': {'confirmed': {'value': 'Item 2.04: Serviço: conferência de caixas; Unidade: lote; Quantidade: 6',
                                                     'source': 'escopo fictício conferido'}},
                        'measurement': {'confirmed': {'value': 'Medição do item 2.04: Unidade: lote; Evento: vistoria da entrega; '
                                                               'Evidência: ficha assinada; Aceite: validação da fiscalização',
                                                       'source': 'critério fictício confirmado'}}}}
    exchanges = []

    def say(message, **options):
        response = reply(state, message, **options)
        exchanges.append({'user': message, 'kuma': response})
        return response

    begin = say('Quero montar uma ET e depois preparar a PPU, por onde começo?')
    refused = say('Já podemos montar a PPU agora?')
    answered_location = say('O serviço será na Oficina de Encadernação.')
    incomplete = say('São 18 dias úteis.')
    answered_period = say('São 18 dias úteis após a ordem de serviço.')
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'entrevista.json'
        saved = save_interview_checkpoint(path, state, interview_id='chat-et-ficticia', revision=1)
        technical = draft_et_from_interview(path, interview_id='chat-et-ficticia', revision=1,
                                           expected_sha256=saved['sha256'], et_id='et-chat-ficticia', et_updated_at=STAMP,
                                           contract_number='FICTICIO-CHAT-ET', include_all_sections=True)
        et = technical['document']
        premature = say('Pode gerar a PPU com essa revisão?', approved=et)
        approved = deepcopy(et)
        approved['status'] = 'approved'
        for row in approved['content']['sections']:
            if row['number'] in technical['provenance']:
                row['status'] = 'approved'
        plan = say('Agora pode montar a PPU com a ET aprovada?', approved=approved)
    item, = plan['draft']['document']['content']['ppu_items']
    checks = {'natural_start': begin['focus'] == 'serviceLocation', 'approval_required_requested_early': refused['reason'] == 'gps_document_unapproved',
              'location_confirmed': technical['provenance']['5']['confirmed']['value'] == 'Oficina de Encadernação',
              'asks_historical_confirmation': answered_location['focus'] == 'serviceDuration' and '90 dias corridos' in answered_location['answer'],
              'missing_start_event': incomplete['status'] == 'review' and 'evento inicia' in incomplete['answer'],
              'period_confirmed': answered_period['status'] == 'ready_for_review',
              'draft_kept': et['status'] == 'draft' and len(et['content']['sections']) == 13,
              'source_pinned': plan['draft']['source_et']['document_sha256'] == gps_document_sha256(approved),
              'draft_et_refused': premature['reason'] == 'gps_document_unapproved',
              'quantity_from_section': item['itemNumber'] == '2.04' and item['quantity'] == '6' and item['unit'] == 'lotes'
              and 'Quantidade: 6' in item['sourceSection6Excerpt'],
              'answer_includes_item': 'item 2.04 com 6 lotes' in plan['answer'],
              'ppu_stays_draft': plan['draft']['document']['status'] == 'draft'}
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': all(checks.values()), 'promoted': False, 'fictional': True, 'passed': sum(checks.values()),
              'checks': checks, 'exchanges': exchanges, 'et': et}
    write_report(output, report)
    print(f"Natural ET-to-PPU dialogue: {report['passed']}/{len(checks)}")
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed])
    return report['complete']


def run_paraphrases(profile, source, output):
    active, previous = read(profile), read(source)
    if not previous['complete'] or previous['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the verified dialogue')
    approved = deepcopy(previous['et'])
    approved['status'] = 'approved'
    for row in approved['content']['sections']:
        if row['content'].strip() and row['number'] in {'2', '5', '6', '9', '11'}:
            row['status'] = 'approved'
    state = {'checklist': ['serviceLocation'], 'fields': {}}
    held = (
        ('Me ajuda com a especificação para esse serviço?', 'interview', False),
        ('Preciso elaborar uma especificação técnica.', 'interview', False),
        ('Quero começar a especificação e depois fazer a PPU.', 'interview', False),
        ('Monte a planilha de preços unitários a partir da ET aprovada.', 'draft', True),
        ('Prepare a planilha técnica com a ET aprovada.', 'draft', True),
        ('Pode fazer a PPU agora?', 'review', False),
        ('Quais campos vão na PPU?', 'guidance', True),
        ('O que deve constar na especificação técnica?', 'guidance', False),
        ('Só quero entender a PPU sem gerar uma planilha.', 'guidance', True),
        ('Não gere a PPU. Me explica o processo.', 'guidance', True),
        ('Estou pensando em montar uma ET.', 'review', False),
        ('ET ou PPU?', 'review', True),
        ('Vamos executar na Oficina Norte ou na Oficina Sul.', 'review', False),
        ('O serviço será na Oficina Norte.', 'ready_for_review', False),
    )
    cases = []
    for question, expected, has_approval in held:
        snapshot = deepcopy(state)
        document = approved if has_approval else None
        before = reply(deepcopy(snapshot), question, approved=document)
        after = reply(snapshot, question, approved=document, natural=True)
        cases.append({'question': question, 'expected_status': expected, 'before': before, 'after': after,
                      'before_exact': before['status'] == expected and ('draft' in before) == (expected == 'draft'),
                      'after_exact': after['status'] == expected and ('draft' in after) == (expected == 'draft')
                      and (snapshot['fields'] == state['fields'] or expected == 'ready_for_review')})
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'fictional': True, 'cases': cases,
              'before': sum(row['before_exact'] for row in cases), 'after': sum(row['after_exact'] for row in cases)}
    write_report(output, report)
    print(f"ET and PPU paraphrases: {report['before']} -> {report['after']}/{len(cases)}", flush=True)
    for row in cases:
        if not row['after_exact']:
            print(row['question'], row['after'].get('status'), row['after'].get('reason'), flush=True)
    return report['after'] == len(cases)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--paraphrases', action='store_true')
    args = parser.parse_args()
    verify = run_paraphrases if args.paraphrases else run
    if not verify(args.profile, args.source, args.output):
        raise SystemExit(1)

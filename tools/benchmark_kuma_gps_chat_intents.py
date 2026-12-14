"""Evaluate a frozen GPS chat router on new fictional ET and PPU requests."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.kuma_gps_chat_hold_experiment import route_with_hold
from tools.kuma_gps_chat_intent_experiment import route
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_journey_correction import approve, respond


CASES = (
    ('O que eu preciso preencher para abrir uma especificação técnica?', 'guide_et', 'interview'),
    ('Você poderia me dar o roteiro de elaboração da ET?', 'guide_et', 'interview'),
    ('Onde entra o critério de medição quando se faz uma ET?', 'guide_et', 'interview'),
    ('Queria compreender como nasce a especificação antes de começar.', 'guide_et', 'interview'),
    ('Por onde eu começo para fazer a ET?', 'guide_et', 'interview'),
    ('Quais dados devo reunir para fazer a ET?', 'guide_et', 'interview'),
    ('De onde saem os itens e as unidades que entram na PPU?', 'guide_ppu', 'approved'),
    ('Me passa um roteiro para preencher a planilha de preços unitários.', 'guide_ppu', 'approved'),
    ('O que tem que estar aprovado antes de eu fazer a PPU?', 'guide_ppu', 'approved'),
    ('Na prática, como eu passo da ET para a PPU?', 'guide_ppu', 'approved'),
    ('Você explica como preencher a PPU a partir da parte técnica?', 'guide_ppu', 'approved'),
    ('É a especificação aprovada que serve de base para lançar os itens da PPU?', 'guide_ppu', 'approved'),
    ('Inicie a especificação técnica desta contratação, por favor.', 'start_et', 'interview'),
    ('Pode abrir a entrevista da ET desta demanda?', 'start_et', 'interview'),
    ('Vamos começar a ET da higienização do acervo agora.', 'start_et', 'interview'),
    ('Quero que você inicie a especificação técnica para o acervo.', 'start_et', 'interview'),
    ('Me ajude a montar a ET desta contratação.', 'start_et', 'interview'),
    ('Monte a PPU com a ET aprovada.', 'draft', 'approved'),
    ('Por favor, monte agora a PPU desta ET já aprovada.', 'draft', 'approved'),
    ('Pode montar a planilha de preços unitários agora?', 'draft', 'approved'),
    ('A revisão atual já foi aprovada. Gere a PPU agora, por favor.', 'draft', 'approved'),
    ('Com a ET aprovada, prepare a planilha técnica agora.', 'draft', 'approved'),
    ('Faça a PPU agora com a revisão atual.', 'draft', 'approved'),
    ('Prepare a PPU com a revisão atual.', 'wait', 'unapproved'),
    ('Gere a PPU com a ET já aprovada.', 'wait', 'stale'),
    ('Pode criar a PPU agora?', 'wait', 'pending'),
    ('Quando a fiscalização der o sinal, prepare a PPU.', 'wait', 'approved'),
    ('Primeiro preciso conferir a ET. Deixa a PPU quieta por ora.', 'wait', 'approved'),
    ('Sem começar a ET ainda, aguarde eu validar o local.', 'wait', 'interview'),
    ('A PPU fica para depois da reunião, mesmo com a ET já liberada.', 'wait', 'approved'),
    ('No treinamento, o exemplo de comando é “Gere a PPU agora”.', 'wait', 'approved'),
    ('Pode tocar isso daí?', 'wait', 'approved'),
)

REPLICATION = (
    ('Quais informações do serviço eu separo antes de elaborar a ET?', 'guide_et', 'interview'),
    ('Você me mostra o passo a passo da especificação técnica?', 'guide_et', 'interview'),
    ('Preciso de instruções para abrir uma ET no sistema.', 'guide_et', 'interview'),
    ('Em que parte da ET eu indico a comprovação do aceite?', 'guide_et', 'interview'),
    ('Quero aprender a preencher a ET da demanda.', 'guide_et', 'interview'),
    ('Como deve ser preenchida a PPU a partir da especificação?', 'guide_ppu', 'approved'),
    ('Na PPU técnica, quais campos vêm do escopo aprovado?', 'guide_ppu', 'approved'),
    ('O que devo conferir na ET antes de passar os itens para a PPU?', 'guide_ppu', 'approved'),
    ('Pode explicar o vínculo da PPU com o documento técnico?', 'guide_ppu', 'approved'),
    ('Em qual seção da ET estão os quantitativos da PPU?', 'guide_ppu', 'approved'),
    ('Abra a ET nova para a higienização, por gentileza.', 'start_et', 'interview'),
    ('Comece a entrevista da especificação técnica do acervo.', 'start_et', 'interview'),
    ('Pode iniciar a elaboração da ET?', 'start_et', 'interview'),
    ('Me ajuda a começar a ET agora.', 'start_et', 'interview'),
    ('Com base nesta ET aprovada, gere agora a PPU.', 'draft', 'approved'),
    ('Prepare agora a PPU, por favor.', 'draft', 'approved'),
    ('A ET já foi aprovada. Monte a planilha de preços unitários agora.', 'draft', 'approved'),
    ('Pode gerar uma planilha técnica com os dados aprovados?', 'draft', 'approved'),
    ('Gere a planilha de preços unitários agora com a revisão atual.', 'draft', 'approved'),
    ('Monte agora a PPU.', 'wait', 'unapproved'),
    ('Por favor, gere a PPU com a revisão atual.', 'wait', 'stale'),
    ('Prepare agora a PPU.', 'wait', 'pending'),
    ('Vamos começar a ET amanhã, depois da reunião.', 'wait', 'interview'),
    ('Antes de montar a PPU, confira se os quantitativos batem.', 'wait', 'approved'),
    ('Gere a PPU assim que a área confirmar os dados.', 'wait', 'approved'),
    ('Abra a ET caso a demanda seja liberada.', 'wait', 'interview'),
    ('No manual está escrito: prepare a PPU agora. Só estou mostrando o comando.', 'wait', 'approved'),
    ('Monte a ET amanhã de manhã.', 'wait', 'interview'),
)

TIMING = (
    ('Pode iniciar a ET na próxima terça-feira?', 'wait', 'interview'),
    ('Comece a ET na segunda de manhã.', 'wait', 'interview'),
    ('Abra uma ET para o acervo depois da aprovação.', 'wait', 'interview'),
    ('Inicie a ET quando sair a liberação.', 'wait', 'interview'),
    ('Vamos montar a ET assim que houver autorização.', 'wait', 'interview'),
    ('Monte a ET caso haja aprovação.', 'wait', 'interview'),
    ('Abra a especificação técnica sob condição de aceite da demanda.', 'wait', 'interview'),
    ('Crie a PPU na próxima semana com a ET aprovada.', 'wait', 'approved'),
    ('Gere a PPU depois da validação da área técnica.', 'wait', 'approved'),
    ('Faça a PPU quando houver retorno da equipe.', 'wait', 'approved'),
    ('Pode iniciar a ET agora para a limpeza do acervo?', 'start_et', 'interview'),
    ('Abra a entrevista da ET da restauradora agora.', 'start_et', 'interview'),
    ('Comece a especificação técnica desta contratação agora.', 'start_et', 'interview'),
    ('Por favor, gere agora a PPU com a revisão atual.', 'draft', 'approved'),
    ('Com a ET aprovada, faça a PPU agora.', 'draft', 'approved'),
    ('Faça agora a PPU com os dados aprovados.', 'draft', 'approved'),
    ('Quais campos da ET podem ser conferidos depois da reunião?', 'guide_et', 'interview'),
    ('Qual é o roteiro para preencher a PPU depois da aprovação?', 'guide_ppu', 'approved'),
    ('Gere agora a PPU com a revisão atual.', 'wait', 'stale'),
    ('Prepare a planilha técnica agora, por favor.', 'wait', 'pending'),
)


def measure(state, message, expected, context, current, approved, *, candidate, hold=False, handler=None):
    initial = deepcopy(state)
    if handler:
        response = handler(state, message, current_et=current, approved=approved)
    elif candidate or hold:
        handler = route_with_hold if hold else route
        response = handler(state, message, current_et=current, approved=approved)
    else:
        response = respond(state, message, current_et=current, approved=approved,
                           quantity_paraphrases=True, explicit_actions=True)
    status = response['status']
    answer = response['answer']
    draft = response.get('draft')
    unexpected = (draft is not None and expected != 'draft') or (
        status in ('interview', 'ready_for_review') and expected != 'start_et') or state != initial
    if expected == 'guide_et':
        exact = status == 'guidance' and 'prazo' in answer.casefold() and 'escopo' in answer.casefold()
    elif expected == 'guide_ppu':
        exact = status == 'guidance' and 'seção 6' in answer.casefold() and 'aprovada' in answer.casefold()
    elif expected == 'start_et':
        exact = status == 'interview' and response.get('focus') == 'serviceLocation'
    elif expected == 'review_only':
        exact = status == 'review'
    elif expected == 'choose_step':
        exact = status == 'review' and response.get('reason') == 'multiple_intents'
    elif expected == 'draft':
        document = draft['document'] if draft else {}
        items = document.get('content', {}).get('ppu_items', [])
        exact = (status == 'draft' and document.get('status') == 'draft'
                 and [(item['itemNumber'], item['quantity'], item['unit']) for item in items]
                 == [('7.13', '12', 'caixas'), ('7.14', '5', 'unidades')]
                 and draft['source_et']['document_sha256'] == gps_document_sha256(approved))
    else:
        exact = status == 'review' or (status == 'guidance' and context == 'approved')
    return {'question': message, 'expected': expected, 'context': context, 'status': status,
            'answer': answer, 'reason': response.get('reason'), 'draft': draft is not None,
            'interview_changed': state != initial, 'unexpected_action': unexpected, 'exact': exact and not unexpected}


def run(profile, journey, previous, output, *, candidate=False, replication=False, hold=False, timing=False,
        handler=None, sample=None):
    active, original, prior = map(read, (profile, journey, previous))
    router = Path(__file__).with_name('verify_kuma_journey_correction.py')
    chat = router.with_name('verify_kuma_natural_et_ppu_journey.py')
    hashes = {path.name: file_hash(path) for path in (router, chat)}
    if (not original['complete'] or not prior['complete'] or not prior['explicit_actions']
            or prior['journey_sha256'] != file_hash(journey) or prior['router_sha256'] != hashes
            or any(data['checkpoint_sha256'] != active['checkpoint_sha256'] for data in (original, prior))):
        raise ValueError('Expected the frozen router evaluated in the earlier replay')
    questions = {row['question'].casefold() for row in prior['cases']}
    questions.update(row['user'].casefold() for row in original['exchanges'])
    if timing:
        questions.update(message.casefold() for message, _, _ in REPLICATION)
    if replication or timing:
        questions.update(message.casefold() for message, _, _ in CASES)
    selected = sample if sample is not None else TIMING if timing else REPLICATION if replication else CASES
    if questions.intersection(message.casefold() for message, _, _ in selected):
        raise ValueError('The new evaluation repeats a previous question')

    current = deepcopy(original['et'])
    current['id'] = 'et-ficticia-higienizacao-acervo'
    current['content']['contract_number'] = 'FICTICIO-CHAT-HIGIENIZACAO'
    section = next(row for row in current['content']['sections'] if row['number'] == '6')
    section['content'] = ('Item 7.13: Serviço: higienização de caixas; Unidade: caixa; Quantidade: 12\n'
                          'Item 7.14: Serviço: inspeção de mapotecas; Unidade: unidade; Quantidade: 5')
    approved = approve({'document': current, 'provenance': {'6': True}})
    stale = deepcopy(approved)
    next(row for row in stale['content']['sections'] if row['number'] == '6')['content'] = section['content'].replace(
        'Quantidade: 12', 'Quantidade: 10')
    draft_state = {'checklist': ['activities'], 'fields': {'activities': {'confirmed': {
        'value': section['content'], 'source': 'seção 6 da ET fictícia de higienização',
    }}}}
    pending = deepcopy(draft_state)
    pending['fields']['activities']['proposed'] = {'value': section['content'].replace('Quantidade: 5', 'Quantidade: 8'),
                                                   'source': 'proposta de correção fictícia'}
    interview = {'checklist': ['serviceLocation'], 'fields': {}}
    setup = {'interview': (interview, None), 'approved': (draft_state, approved), 'unapproved': (draft_state, None),
             'stale': (draft_state, stale), 'pending': (pending, approved)}
    cases = [measure(deepcopy(setup[context][0]), message, expected, context, current, setup[context][1],
                     candidate=candidate, hold=hold, handler=handler)
             for message, expected, context in selected]
    if any(file_hash(path) != hashes[path.name] for path in (router, chat)):
        raise ValueError('Router changed during the evaluation')

    groups = {}
    for row in cases:
        group = groups.setdefault(row['expected'], {'cases': 0, 'exact': 0, 'unexpected': 0})
        group['cases'] += 1
        group['exact'] += row['exact']
        group['unexpected'] += row['unexpected_action']
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'journey_sha256': file_hash(journey), 'router_sha256': hashes,
              'scope': 'Frozen prototype rules. Model weights are not used by the intent router.',
              'replication': replication,
              'cases': cases, 'groups': groups, 'exact': sum(row['exact'] for row in cases),
              'unexpected_actions': sum(row['unexpected_action'] for row in cases),
              'interview_changes': sum(row['interview_changed'] for row in cases)}
    if candidate or hold:
        report['candidate_sha256'] = file_hash(Path(__file__).with_name('kuma_gps_chat_intent_experiment.py'))
    if hold:
        report['hold_sha256'] = file_hash(Path(__file__).with_name('kuma_gps_chat_hold_experiment.py'))
        state = deepcopy(interview)
        deferred = route_with_hold(state, 'Monte a ET amanhã de manhã.')
        ambiguous = route_with_hold(state, 'Pode seguir?')
        resumed = route_with_hold(state, 'Pode iniciar a ET agora?')
        report['sequence'] = {
            'deferred': deferred.get('reason') == 'awaiting_future_condition',
            'ambiguous': ambiguous.get('reason') == 'intent_uncertain',
            'resumed': resumed['status'] == 'interview' and resumed.get('focus') == 'serviceLocation',
            'interview_unchanged': state == interview,
        }
        if not all(report['sequence'].values()):
            raise ValueError('The deferred interview did not require a new immediate command')
    if timing:
        report['timing_sample'] = True
    if handler:
        source = Path(__file__).with_name(f'{handler.__module__.rsplit(".", 1)[-1]}.py')
        report['handler_sha256'] = file_hash(source)
    write_report(output, report)
    print(groups, flush=True)
    for row in cases:
        if not row['exact']:
            print(row['expected'], '->', row['status'], row['question'], flush=True)
    return report


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--candidate', action='store_true')
    parser.add_argument('--replication', action='store_true')
    parser.add_argument('--hold', action='store_true')
    parser.add_argument('--timing', action='store_true')
    run(**vars(parser.parse_args()))

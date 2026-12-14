"""Propose the next research interview question while retaining confirmed GPS facts."""
import argparse
from copy import deepcopy
import json
from pathlib import Path


FIELDS = {
    'objectDescription': ('objeto','Qual serviço precisa ser contratado e qual resultado deve entregar?'),
    'hasExistingContract': ('existência de contratação anterior','Houve uma contratação anterior relacionada?'),
    'sapContractNumber': ('número do contrato anterior','Qual é o número do contrato anterior?'),
    'familyCode': ('família da contratação','Qual é a família confirmada para o objeto desta contratação?'),
    'serviceLocation': ('local de execução','Em que instalação ou local o serviço será executado?'),
    'serviceDuration': ('prazo de execução','Qual é o prazo de execução e qual evento inicia a contagem?'),
    'measurement': ('critério de medição','Qual evento, unidade e evidência confirmam a medição da entrega?'),
    'intro': ('justificativa','Qual necessidade da demanda deve constar na introdução da ET?'),
    'references': ('documentos de referência','Quais documentos se aplicam e quais são as revisões vigentes?'),
    'definitions': ('definições','Quais termos precisam ser definidos para executar ou verificar o serviço?'),
    'activities': ('atividades','Quais são os itens técnicos, suas unidades, quantidades e atividades incorporadas?'),
    'requirements': ('requisitos','Quais requisitos técnicos e critérios de aceitação devem ser verificados?'),
    'team': ('equipe','Quais funções, qualificações e responsabilidades a equipe precisa cobrir?'),
    'subcontracting': ('subcontratação','A subcontratação é permitida nesta demanda e em quais condições?'),
    'contractor_obligations': ('obrigações da contratada','Quais entregas e responsabilidades cabem à contratada?'),
    'petrobras_obligations': ('obrigações da Petrobras','Quais acessos, informações e responsabilidades cabem à Petrobras?'),
}


def _evidence(value):
    if value is None:
        return None
    if (not isinstance(value,dict) or not isinstance(value.get('source'),str) or not value['source'].strip()
            or not isinstance(value.get('value'),str) or not value['value'].strip()):
        raise ValueError('Each interview value requires its text and source')
    return deepcopy(value)


def recommend_interview_action(field, evidence):
    """Advise a caller without editing the source state or treating history as approval."""
    if not isinstance(evidence,dict):
        raise ValueError('Interview evidence must be keyed by source role')
    label, question = FIELDS[field]
    confirmed, proposed, historic = (_evidence(evidence.get(role)) for role in ('confirmed','proposed','historical'))
    history = {'historical': historic} if historic else {}
    if confirmed:
        if proposed and ' '.join(proposed['value'].split()) != ' '.join(confirmed['value'].split()):
            return {'field':field,'action':'resolve_conflict','confirmed':confirmed,'proposal':proposed, **history,
                    'question':f'A demanda confirma “{confirmed["value"]}” para {label}. '
                               f'A resposta recente informa “{proposed["value"]}”. Qual valor vale para esta demanda?'}
        return {'field':field,'action':'preserve_confirmed','confirmed':confirmed}
    if proposed:
        proposed_text = ' '.join(proposed['value'].split())
        repeated = historic and proposed_text == ' '.join(historic['value'].split())
        context = 'A proposta repete o valor do histórico. ' if repeated else ''
        return {'field':field,'action':'confirm_proposed_value','proposal':proposed, **history,
                'question':f'{context}Confirma “{proposed["value"]}” para {label} nesta contratação?'}
    if historic:
        return {'field':field,'action':'confirm_historical_reference','historical':historic,
                'question':f'O histórico registra “{historic["value"]}” para {label}. {question}'}
    return {'field':field,'action':'request_missing','question':question}


def next_interview_question(fields, ordered_checklist):
    if not isinstance(fields,dict):
        raise ValueError('Use a map from field names to evidence')
    if (not isinstance(ordered_checklist,list)
            or any(not isinstance(field,str) or field not in FIELDS for field in ordered_checklist)
            or len(set(ordered_checklist))!=len(ordered_checklist)):
        raise ValueError('Use a list of distinct known fields in the applicable checklist order')
    decisions=[recommend_interview_action(field,fields.get(field,{})) for field in ordered_checklist]
    outstanding=[row for row in decisions if row['action']!='preserve_confirmed']
    next_step=next((row for row in outstanding if row['action']=='resolve_conflict'),None)
    return {'action':next_step or (outstanding[0] if outstanding else {'action':'ready_for_review'}),
            'confirmed':[row for row in decisions if row['action']=='preserve_confirmed']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state',type=Path)
    args=parser.parse_args()
    state=json.loads(args.state.read_bytes())
    print(json.dumps(next_interview_question(state['fields'],state['checklist']),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()

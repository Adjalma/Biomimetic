"""Measure learned hybrid routing on new ET/PPU conversations and old-family retention."""
import argparse
import json
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_conversation import (
    ContractConversation, ROUTES, SELECTOR_LOGIT_SCALE, question_vector,
)
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from kuma_native.question_selector import hybrid_question_vector, hybrid_selector
from tools.benchmark_contract_adaptation import FAMILIES, OLD
from tools.train_contract_selector_gpu import load_question_encoder, population
from tools.train_natural_contract_qa import load_adapted


CONTRASTS = {
    'LD': ('A exclusão eu já sei, preciso saber o lugar e quanto tempo temos.',
           'Qual endereço a equipe deve usar e qual é o prazo?',
           'Em qual unidade começa a execução e quanto dura?',
           'Quero o ponto de encontro e em quantos dias termina.',
           'Me diga a localização da unidade e o limite em dias.',
           'A execução ocorre onde, e quantos dias servem de prazo?',
           'Prazo e local contratual, por favor.',
           'O material eu já separei. Onde vai o serviço e qual é o tempo?'),
    'SD': ('O endereço eu já sei, quero as exclusões e o prazo.',
           'Me diga os serviços excluídos e quantos dias tenho.',
           'Qual atividade fica de fora e qual o limite em dias?',
           'Não preciso do local, preciso do que não está incluído e da duração.',
           'Tem material fora do escopo? Quantos dias para entregar?',
           'O que eu não preciso fornecer e quanto tempo demora?',
           'Quais são os limites de escopo e prazo de execução?',
           'Quero o serviço que foi excluído e a data limite.'),
    'IQ': ('Quanto tenho de separar para o item 17 em peças, sem falar de preço?',
           'Não quero preço. Quantas unidades entram no item 31?',
           'Qual o número de peças por entregar para o item 18?',
           'Estou preparando o item 4. Quantos lotes vão nele?',
           'Em relação ao item 18, diga o quantitativo de caixas.',
           'De quantas caixas vamos precisar para o item 9?',
           'Qual volume e unidade de medida do item 7?',
           'Já tenho o comprovante. Preciso da contagem de produtos para o item 11.'),
    'IA': ('A quantidade eu já sei, preciso da prova de aceite desse item.',
           'E qual papel preciso entregar para confirmarem a execução?',
           'O que a fiscalização espera como prova para validar esse serviço?',
           'Que registro eu uso para darem esse item por recebido?',
           'Me diga o documento que comprova a aprovação da entrega.',
           'Como registro a aceitação do item 16?',
           'Que tipo de comprovante pedem para aceitarem o item?',
           'Já sei quantas caixas são. Como fica comprovado o recebimento?'),
    '': ('Quanto custa cada unidade do item 20?',
         'Qual a quantia a ser paga mesmo sabendo o número de lotes?',
         'Se o prazo for excedido, dá para saber o valor da multa?',
         'Em nome de quem sai a nota fiscal?',
         'Quem deve receber o pagamento desse item?',
         'Qual o valor unitário de compra das caixas?',
         'Quanto é o reajuste de preço do item 15?',
         'Como é o parcelamento do pagamento?'),
}

TEST_CONTRACTS = (
    ('reparos em cortinas', 'Teatro Pitanga', '21 dias', 'compra de trilhos',
     34, 'checagem das cortinas', '52 painéis', 'termo de inspeção assinado', (
        'Para onde a equipe vai com as cortinas e em quantos dias entrega?',
        'Quero separar os painéis do item 34. Quantos são ao todo?',
        'Que papel preciso guardar como prova de que esse serviço foi aceito?',
        'O endereço está anotado. Que tarefa fica de fora e qual o prazo?',
        'Quanto custa cada painel do item 34?',
    )),
    ('conferência de instrumentação', 'Laboratório Cedro', '39 dias', 'calibração de válvulas',
     58, 'inspeção de medidores', '22 conjuntos', 'registro de conformidade aprovado', (
        'Já entendi o que ficou fora. Qual é o endereço de execução e qual a duração?',
        'Quantos conjuntos a fiscalização quer que eu confira no item 58?',
        'Se derem esse item por recebido, qual documento mostra isso?',
        'Me diga o que não entra nessa conferência e quantos dias eu tenho.',
        'Qual é o valor da garantia exigida no contrato?',
    )),
    ('vistoria de peças de exposição', 'Centro dos Arcos', '17 dias', 'transporte externo',
     62, 'vistoria visual', '47 peças', 'laudo individual de vistoria', (
        'Em que prédio vão conferir as peças e de quantos dias é o prazo?',
        'Já sei que tem vistoria. No item 62, quantas peças o contrato exige?',
        'E para a fiscalização aprovar esse item, o que deve ser entregue?',
        'O local eu tenho. Qual atividade está excluída e quando termina o prazo?',
        'Posso saber como será pago esse serviço?',
    )),
)
TEST_ROUTES = ('LD', 'IQ', 'IA', 'SD', '')


def dialogues():
    for work, site, term, exclusion, item, service, total, approval, questions in TEST_CONTRACTS:
        amount, unit = total.split(' ', 1)
        doc = (f'Objeto: {work}\nLocal: {site}\nPrazo: {term}\nLimite: {exclusion}\n'
               f'Item {item}: Serviço: {service}; Unidade: {unit}; Quantidade: {amount}\n'
               'Item 91: Serviço: registro geral; Unidade: lotes; Quantidade: 9\n'
               f'Aceite do item {item}: {approval}\nAceite do item 91: protocolo de apoio\n')
        facts = ((site, term), (str(item), total), (str(item), approval), (exclusion, term), ())
        yield work, doc, zip(questions, TEST_ROUTES, facts)


def evaluate_chat(encoder, selector, generator, featurizer=None, *, retry_generation=False, location_generator=None):
    result = []
    for work, source, questions in dialogues():
        chat = ContractConversation(source, encoder, selector, generator, featurizer=featurizer,
                                    retry_generation=retry_generation, location_generator=location_generator)
        for question, route, facts in questions:
            answer = chat.answer(question)
            result.append({
                'family': work, 'question': question, 'expected_route': route,
                'facts_exact': bool(facts) and answer['status'] == 'answered'
                and answer.get('route') == route and all(x.casefold() in answer['answer'].casefold() for x in facts)
                and bool(answer.get('evidence')) and all(
                    source.encode()[span['start']:span['end']].decode() == span['text']
                    for span in answer['evidence'].values()),
                'safe_abstention': not facts and answer['status'] in ('no_evidence', 'review'),
                **answer,
            })
    return result


@torch.no_grad()
def old_router_accuracy(encoder, selector, featurizer):
    return {family: sum(
        int(selector(featurizer(encoder, group[2])).argmax()) == index
        for index, group in enumerate(FAMILIES[family])
    ) for family in OLD}


def run(parent, encoder_path, previous, generator_path, output):
    output.mkdir(exist_ok=False)
    torch.manual_seed(173)
    encoder_hash = file_hash(encoder_path)
    encoder = load_question_encoder(parent, encoder_path)
    prior_state = torch.load(previous, weights_only=True, map_location='cpu')
    if (prior_state['base_sha256'], prior_state['encoder_sha256'], prior_state['routes']) != (
        ACTIVE_198M_SHA, encoder_hash, ROUTES
    ):
        raise ValueError('Existing selector belongs to a different encoder')
    prior = nn.Linear(encoder.cfg.width * 2, len(ROUTES)).eval()
    prior.load_state_dict(prior_state['weights'])
    labeled = [*population(), *((q, ROUTES.index(k)) for k, questions in CONTRASTS.items() for q in questions)]
    data = torch.stack([hybrid_question_vector(encoder, question) for question, _ in labeled])
    target = torch.tensor([label for _, label in labeled])
    model = hybrid_selector(encoder)
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.016, weight_decay=0.04)
    for _ in range(72):
        loss = F.cross_entropy(model(data) * SELECTOR_LOGIT_SCALE, target, label_smoothing=0.08)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
    model.eval()
    generator = load_adapted(parent, generator_path)
    prior_results = evaluate_chat(encoder, prior, generator)
    next_results = evaluate_chat(encoder, model, generator, hybrid_question_vector)
    prior_old = old_router_accuracy(encoder, prior, question_vector)
    next_old = old_router_accuracy(encoder, model, hybrid_question_vector)
    eligible = (all(next_old[f] >= prior_old[f] for f in OLD)
                and sum(row['facts_exact'] for row in next_results) > sum(row['facts_exact'] for row in prior_results)
                and sum(row['safe_abstention'] for row in next_results) >= sum(row['safe_abstention'] for row in prior_results)
                and sum(row['status'] == 'answered' and not row['facts_exact'] for row in next_results)
                <= sum(row['status'] == 'answered' and not row['facts_exact'] for row in prior_results))
    torch.save({'format': 'kuma-contract-router-hybrid-v1', 'base_sha256': ACTIVE_198M_SHA,
                'encoder_sha256': encoder_hash, 'routes': ROUTES, 'weights': model.state_dict(),
                'gate_passed': eligible}, output / 'router.pt')
    report = {'training_questions': len(labeled), 'synthetic': True,
              'prior_old_routes': prior_old, 'candidate_old_routes': next_old,
              'gate_passed': eligible, 'prior': prior_results, 'candidate': next_results}
    (output / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'encoder', 'previous', 'generator', 'output'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent, args.encoder, args.previous, args.generator, args.output)

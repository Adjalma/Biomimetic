"""Compare Reptile and sequential updates on the Kuma document question selector."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.continuation import load_parent
from kuma_native.contract_conversation import ContractConversation, ROUTES, SELECTOR_LOGIT_SCALE, question_vector
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from tools.train_natural_contract_qa import load_adapted


# Within a family, each row has support 1, support 2, and a separate query.
# Rows follow the evidence routes LD, IA, IQ, SD, then no available evidence.
FAMILIES = {
    'acervo': (
        ('Onde o acervo será tratado e em quanto tempo?', 'Qual o local e a duração da catalogação?', 'Me passe o endereço e o prazo do acervo.'),
        ('Qual laudo comprova o aceite do item 7?', 'Que recibo confirma a entrega do item 18?', 'Para aceitar o volume, que comprovante pedem?'),
        ('Quantos livros foram previstos no item 32?', 'Qual é a quantidade do item 18?', 'Quantos exemplares o acervo precisa receber?'),
        ('O que fica fora da catalogação e qual o prazo?', 'Quais são as exclusões e os dias para entregar?', 'Me fale das restrições de escopo e do tempo.'),
        ('Quanto custa a catalogação?', 'Qual é o valor da multa?', 'O preço do serviço aparece?'),
    ),
    'fachadas': (
        ('Me diga o local da vistoria e o prazo.', 'Em qual fachada e em quantos dias?', 'Onde vai ser a vistoria e quando acaba?'),
        ('O que devo apresentar para aceitarem o item 5?', 'Como fica comprovado o aceite do item 8?', 'Que evidência demonstra a aprovação da fachada?'),
        ('O item 5 cobre quantos painéis?', 'Qual o total de fachadas no item 11?', 'Quantos trechos precisam de vistoria?'),
        ('O que não inclui e até quando termino?', 'Além do escopo excluído, preciso saber a duração.', 'Qual serviço fica excluído e qual o prazo?'),
        ('Quem é dono do prédio?', 'Qual penalidade se houver atraso?', 'Em quantas parcelas a empresa recebe?'),
    ),
    'viveiro': (
        ('Onde faremos o plantio e qual o prazo?', 'Quero o lugar e quantos dias temos.', 'Em que lugar e quando precisa acabar a entrega?'),
        ('Que ficha prova o recebimento do item 12?', 'Qual é a prova de aceite do item 40?', 'Qual papel deve registrar a aprovação das mudas?'),
        ('Quantas mudas prevê o item 12?', 'Quantos lotes teremos no item 14?', 'Qual a contagem de mudas a entregar?'),
        ('O que exclui do plantio e quanto tempo tem?', 'Qual exclusão do viveiro e prazo de execução?', 'O que fica de fora e em quantos dias entrego?'),
        ('Qual a cotação do lote?', 'Qual o valor da garantia?', 'Posso faturar antes da entrega?'),
    ),
    'sinalizacao': (
        ('Em qual endereço vão instalar e qual a data limite?', 'Onde é o serviço e qual a duração dele?', 'Onde preciso montar e em quanto tempo?'),
        ('Que documento atesta a montagem do item 2?', 'Como demonstrar que aceitaram o item 6?', 'O que serve de comprovante de aprovação?'),
        ('Qual o quantitativo das placas do item 2?', 'O item 9 pede quantas placas?', 'Qual número de placas precisa ser entregue?'),
        ('Que tarefa não está incluída e qual a duração?', 'O que fica fora do serviço e qual prazo temos?', 'Quero a exclusão do serviço e o tempo para fazer.'),
        ('Dá para saber a forma de pagamento?', 'O documento diz se existe reajuste?', 'Há indicação de garantia contratual?'),
    ),
    'cenografia': (
        ('Em que galpão fazemos a montagem e quantos dias temos?', 'Me confirma endereço e duração da montagem.', 'Para montar o cenário, onde a equipe vai e qual o limite de dias?'),
        ('Que comprovante deixa o item 17 aprovado?', 'Qual registro entrego no aceite do item 3?', 'E como eu comprovo o aceite desse item?'),
        ('Quantas peças estão no item 17?', 'Qual o volume de peças no item 3?', 'Preciso preparar quantas peças do item 17?'),
        ('O que a equipe deixa de fazer e até quando tem de terminar?', 'Qual parte ficou de fora e em quanto tempo entrego?', 'Além da montagem, qual serviço foi excluído e qual prazo vale?'),
        ('Quanto fica o cachê?', 'Vão pagar em parcelas?', 'O contrato fala da multa por atraso?'),
    ),
    'cartografia': (
        ('Onde fazemos a digitalização e quanto tempo dura?', 'Qual unidade recebe o trabalho e quando ele vence?', 'Que endereço eu passo à equipe e em quantos dias ela termina?'),
        ('Como confirmam que o item 9 foi aceito?', 'Que papel prova que aprovaram o item 28?', 'Qual documento vale para comprovar o aceite desse item?'),
        ('Quantas pranchas o item 9 cobre?', 'Que quantidade consta no item 28?', 'No fim, quantas pranchas preciso preparar para o item 9?'),
        ('Qual trabalho não está no escopo e quais os dias permitidos?', 'Me fala o que fica de fora e a data de entrega.', 'O que eu posso deixar fora da digitalização e qual o prazo?'),
        ('É possível consultar a nota fiscal?', 'Quanto é a retenção do pagamento?', 'Diz se o pagamento será parcelado?'),
    ),
}
OLD = ('acervo', 'fachadas', 'viveiro', 'sinalizacao')
NEW = ('cenografia', 'cartografia')


def encode(model):
    return {family: [(question_vector(model, question), label, question)
                     for label, variants in enumerate(rows) for question in variants]
            for family, rows in FAMILIES.items()}


def partition(rows, index):
    return [row for i, row in enumerate(rows) if i % 3 in index]


def update(model, rows, lr=0.9):
    x = torch.stack([row[0] for row in rows])
    y = torch.tensor([row[1] for row in rows])
    loss = F.cross_entropy(model(x) * SELECTOR_LOGIT_SCALE, y)
    gradients = torch.autograd.grad(loss, tuple(model.parameters()))
    with torch.no_grad():
        for weight, gradient in zip(model.parameters(), gradients):
            weight.sub_(lr * gradient)


@torch.no_grad()
def hits(model, rows):
    x = torch.stack([row[0] for row in rows])
    return int((model(x).argmax(-1) == torch.tensor([row[1] for row in rows])).sum())


def schedule(seed, parents, steps=32):
    rng = random.Random(seed)
    support = {family: partition(parents[family], (0, 1)) for family in OLD}
    return [[(family, [rng.sample(support[family], 5) for _ in range(3)])
             for family in rng.sample(OLD, 2)] for _ in range(steps)]


def paired_models(encoded, seed):
    torch.manual_seed(seed)
    reptile = nn.Linear(encoded[OLD[0]][0][0].numel(), len(ROUTES))
    sequential = deepcopy(reptile)
    schedule_rows = schedule(seed, encoded)
    for tasks in schedule_rows:
        fast_models = []
        for _, minibatches in tasks:
            fast = deepcopy(reptile)
            for rows in minibatches:
                update(fast, rows)
                update(sequential, rows)
            fast_models.append(fast)
        with torch.no_grad():
            for center, values in zip(reptile.parameters(), zip(*(m.parameters() for m in fast_models))):
                center.lerp_(torch.stack(values).mean(0), 0.6)
    return {'reptile': reptile, 'sequential': sequential}


def gate(old_before, old_after, novel_before, novel_after):
    return novel_after > novel_before and all(old_after[family] >= old_before[family] for family in old_before)


def adapt(model, support, memory):
    candidate = deepcopy(model)
    # Match the number of updates across learning methods. Replay is always train-only.
    for start in range(3):
        update(candidate, support)
        update(candidate, memory[start::3], lr=0.3)
    return candidate


def evidence_document(family):
    if family == 'cenografia':
        return (
            'Objeto: Montagem de cenário\nLocal: Galpão Jatobá\nPrazo: 29 dias\nLimite: pintura decorativa\n'
            'Item 17: Serviço: Montagem de painéis; Unidade: peças; Quantidade: 43\n'
            'Item 3: Serviço: Fixação de bases; Unidade: bases; Quantidade: 12\n'
            'Aceite do item 3: termo de fixação\nAceite do item 17: ficha de vistoria assinada\n'
        )
    return (
        'Objeto: Digitalização de mapas\nLocal: Anexo do Ipê\nPrazo: 18 dias\nLimite: restauração de mapas\n'
        'Item 9: Serviço: Digitalização; Unidade: pranchas; Quantidade: 65\n'
        'Item 28: Serviço: Inventário; Unidade: caixas; Quantidade: 11\n'
        'Aceite do item 28: inventário conferido\nAceite do item 9: relatório assinado\n'
    )


def experiment(parent, generator_path, output):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma 198M')
    output.mkdir(exist_ok=False)
    base = load_parent(parent).eval()
    vectors = encode(base)
    old_query = {family: partition(vectors[family], (2,)) for family in OLD}
    replay = [row for family in OLD for row in partition(vectors[family], (0,))]
    records = []
    demo_model = None
    for seed in (17, 23, 41, 67, 101):
        for method, model in paired_models(vectors, seed).items():
            old_before = {family: hits(model, rows) for family, rows in old_query.items()}
            for family in NEW:
                support = partition(vectors[family], (0,))
                query = partition(vectors[family], (2,))
                candidate = adapt(model, support, replay)
                old_after = {name: hits(candidate, rows) for name, rows in old_query.items()}
                novel_before, novel_after = hits(model, query), hits(candidate, query)
                eligible = gate(old_before, old_after, novel_before, novel_after)
                records.append(dict(seed=seed, method=method, family=family, corrections=len(support),
                                    novel_before=novel_before, novel_after=novel_after, novel_cases=len(query),
                                    old_before=old_before, old_after=old_after, old_cases=5 * len(OLD),
                                    eligible=eligible))
                # Fixed demo seed and method. Never pick the best seed on these queries.
                if seed == 17 and method == 'reptile' and family == 'cenografia':
                    demo_model = candidate if eligible else model
                    metadata = {'format': 'kuma-contract-router-v1',
                                'base_sha256': ACTIVE_198M_SHA, 'routes': ROUTES}
                    torch.save({**metadata, 'weights': model.state_dict(), 'gate_passed': False},
                               output / 'router-before-adaptation.pt')
                    torch.save({**metadata, 'weights': demo_model.state_dict(), 'gate_passed': eligible},
                               output / 'router.pt')
                    (output / 'reviewed-support.json').write_text(json.dumps({
                        'family': family, 'source': 'fictional labeled pilot',
                        'corrections': [{'question': q, 'route': ROUTES[y]} for _, y, q in support],
                        'gate_passed': eligible,
                    }, ensure_ascii=False, indent=2))
    (output / 'adaptation.json').write_text(json.dumps({
        'base_sha256': ACTIVE_198M_SHA, 'before_updates_per_method': 32 * 2 * 3,
        'adaptation_updates': 6, 'experimental_gate': 'novel gain and no loss on any old-family query set',
        'replay_train_questions': [{'question': q, 'route': ROUTES[y]} for _, y, q in replay],
        'records': records,
    }, ensure_ascii=False, indent=2))
    generator = load_adapted(parent, generator_path)
    source = evidence_document('cenografia')
    chat = ContractConversation(source, base, demo_model, generator)
    order = (0, 2, 1, 3, 4)
    dialogue = []
    for index in order:
        question = FAMILIES['cenografia'][index][2]
        dialogue.append({'question': question, 'expected_route': ROUTES[index], **chat.answer(question)})
    (output / 'dialogue.json').write_text(json.dumps({'source': source, 'turns': dialogue},
                                                    ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'generator', 'output'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    experiment(args.parent, args.generator, args.output)

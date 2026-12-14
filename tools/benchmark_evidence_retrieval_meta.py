"""Compare retrieval on fictional procedure collections before and after reviewed examples."""
import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.research_sources import Passage, _words, search
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_staircase import FAMILIES, write_report


@dataclass(frozen=True)
class Topic:
    titles: tuple[str, str, str]
    passages: tuple[str, str, str]
    questions: tuple[tuple[str, str, str], tuple[str, str, str], tuple[str, str, str]]


TOPICS = (
    Topic(('Quantidade da ET', 'Total sem confirmação', 'Origem do quantitativo'), (
        'Se a ET estiver sem quantidade, confirme o quantitativo com o responsável antes de preencher a linha da PPU.',
        'Uma planilha com quantidade declarada não substitui o total autorizado na especificação. A linha fica pendente.',
        'Quando a especificação não apresenta o total do serviço, peça confirmação da quantidade antes de lançar o item.',
    ), (
        ('A ET vem sem o total. O que preciso pedir?', 'A PPU tem um número sem confirmação. Como trato?', 'De onde deve sair o total do item?'),
        ('Lançaram um total que a especificação não traz. Qual procedimento?', 'O total de referência está em branco. E agora?', 'Em que fonte confirmo quanto pode ser lançado?'),
        ('Registraram uma quantidade por conta própria. Como confirmo?', 'Eu posso usar o total da planilha com o campo da ET vazio?', 'A especificação deixou em aberto o quanto será entregue. O que faço?'),
    )),
    Topic(('Unidade na PPU', 'Unidade discrepante', 'Base de contagem'), (
        'A unidade da ET deve ser a mesma da PPU, salvo conversão documentada. Lote, peça e hora não são equivalentes.',
        'Divergência de unidade requer confirmar a base da especificação e corrigir o lançamento na planilha.',
        'Confira se a ET mede em unidades e a PPU usa lotes. Ajuste o tipo de contagem antes de comparar os totais.',
    ), (
        ('A PPU usou horas e a ET usa peças. O que confiro?', 'O que faço com unidade divergente na planilha?', 'A ET e a PPU podem usar unidades diferentes?'),
        ('A base de contagem mudou. Qual unidade prevalece?', 'No quadro está lote e na ET está peça. E agora?', 'Como valido uma conversão de unidade?'),
        ('Na planilha contaram por conjuntos, na especificação por peça. Qual regra?', 'Antes de comparar os totais, como resolvo o tipo de unidade?', 'O que faço se a equipe mediu em horas e o item é em unidades?'),
    )),
    Topic(('Evidência de aceite', 'Documento de medição', 'Comprovação do recebimento'), (
        'A ET identifica o laudo ou termo que comprova a medição. O aceite depende da evidência exigida no item.',
        'Use o comprovante indicado no critério de medição. Sem o documento exigido, registre a pendência de aceite.',
        'O comprovante de aceite é o documento previsto na especificação para demonstrar que a execução foi medida.',
    ), (
        ('Qual documento comprova o aceite?', 'Posso medir sem o laudo exigido?', 'O que serve de evidência para aceitar o serviço?'),
        ('Onde vejo o papel exigido na medição?', 'A vistoria foi feita mas falta comprovante. Como fica o aceite?', 'Que registro a especificação exige para provar a medição?'),
        ('Que papel a equipe precisa ter em mãos para aceitar o serviço?', 'Onde eu verifico o documento que confirma a execução?', 'Pode aceitar se ninguém apresentar o comprovante da medição?'),
    )),
    Topic(('Linha repetida', 'Identificador duplicado', 'Unicidade dos itens'), (
        'Um código de item deve aparecer somente uma vez na PPU. Confirme os campos antes de excluir a repetição.',
        'Duas linhas com o mesmo identificador precisam de conferência. Retire a duplicata apenas após verificar os campos.',
        'O item duplicado exige verificar qual entrada deve permanecer. Se dados divergirem, peça revisão antes de excluir.',
    ), (
        ('O mesmo item apareceu duas vezes. Qual ação?', 'Como trato uma linha duplicada?', 'O código está repetido na PPU. Posso excluir?'),
        ('Há dois lançamentos com o mesmo identificador. O que checar?', 'Duas linhas usam o mesmo número. Como decidir?', 'Posso tirar o lançamento repetido sem olhar os campos?'),
        ('Encontrei duas entradas para o mesmo código. Qual fica?', 'O item saiu em dobro no quadro. Como resolvo?', 'O número da linha se repete e os dados não batem. O que faço?'),
    )),
    Topic(('Escopo da especificação', 'Vínculo com objeto', 'Atividade fora da ET'), (
        'A linha técnica da PPU deve ter vínculo explícito com o escopo da ET. Encaminhe atividade sem cobertura para revisão.',
        'Uma tarefa extra depende de previsão no objeto da contratação. Marque como pendente se não houver atividade correspondente.',
        'A planilha não inclui serviço que esteja fora da especificação. Procure a ligação com o objeto antes de aprovar.',
    ), (
        ('Como trato uma atividade fora do escopo?', 'A PPU pode incluir tarefa não prevista na ET?', 'Preciso achar vínculo do item com o objeto?'),
        ('O objeto não menciona esse serviço. Qual ação?', 'Entrou uma tarefa extra no quadro técnico. O que conferir?', 'Onde confirmo que a atividade está coberta?'),
        ('O quadro inclui um serviço que não achei na descrição do objeto. Como decidir?', 'Uma atividade da planilha ficou de fora da ET. Pode validar?', 'Como verifico se estão pedindo algo além do que foi contratado?'),
    )),
    Topic(('Preço no quadro técnico', 'Separação financeira', 'Campo monetário na PPU'), (
        'Preço unitário e valor financeiro pertencem à proposta comercial. A PPU técnica registra quantidades e unidades.',
        'O quadro técnico sem valores monetários fica separado da planilha de preços. Corrija o lançamento de moeda.',
        'Valor em reais na linha técnica deve ser removido do quadro, preservando os campos de quantidade e unidade.',
    ), (
        ('Posso preencher o preço na PPU técnica?', 'Onde fica o valor financeiro do item?', 'Como trato moeda na linha técnica?'),
        ('Tem um campo de preço unitário no quadro técnico. O que faço?', 'É correto colocar valor monetário junto da quantidade técnica?', 'Que informação fica na proposta comercial?'),
        ('A linha técnica ficou com valor em reais. Qual correção?', 'Onde eu registro o custo sem alterar o quadro técnico?', 'Podemos completar a PPU técnica com preço e unidade?'),
    )),
    Topic(('Referência normativa', 'Fonte da norma', 'Comprovação de exigência'), (
        'Confirme a norma citada na fonte antes de declarar que se aplica. Uma referência sem verificação fica pendente.',
        'Uma norma indicada pela planilha deve corresponder a exigência identificável na especificação técnica.',
        'Se o código da norma só aparece na proposta, verifique a especificação e deixe a conclusão em revisão.',
    ), (
        ('A norma aparece apenas na PPU. Como eu verifico?', 'Posso declarar conformidade sem a referência normativa?', 'Qual fonte confirma se a norma se aplica?'),
        ('Alguém anotou uma norma e eu não achei na ET. E agora?', 'Preciso ver a exigência da norma antes de concluir?', 'Que evidência comprova a referência normativa?'),
        ('A sigla de uma norma apareceu só na proposta. É suficiente?', 'De onde vem a exigência dessa norma que citaram?', 'O código normativo não consta da especificação. Qual encaminhamento?'),
    )),
    Topic(('Prazo de entrega', 'Marco de contagem', 'Termo inicial da execução'), (
        'O prazo do item começa no marco declarado na ET, como a nota de empenho ou a ordem de serviço.',
        'A cláusula de prazo informa duração e evento inicial. Confirme a ordem de serviço antes de contar os dias.',
        'Consulte a especificação para saber a partir de qual evento começa a contagem do prazo de entrega.',
    ), (
        ('O prazo conta de qual evento?', 'Quando começo a contar os dias de entrega?', 'Qual trecho informa prazo e marco inicial?'),
        ('De onde começa a contagem da entrega?', 'O que confirma quando os dias passam a valer?', 'O prazo inicia com a ordem de serviço?'),
        ('A equipe contou desde a abertura da compra. Qual evento eu confiro?', 'De que dia parte a contagem do prazo de entrega?', 'Começo a contar o prazo da assinatura ou da ordem?'),
    )),
)


def collection():
    """Keep document objects and language variants disjoint across splits."""
    by_split = {}
    for level, (split, families) in enumerate(FAMILIES.items()):
        records = {}
        for index, family in enumerate(families):
            order = list(range(len(TOPICS)))
            random.Random(1031 + level*25 + index).shuffle(order)
            passages = []
            for position, t in enumerate(order):
                topic = TOPICS[t]
                source = 'obsidian' if position % 2 else 'gps_procedure'
                passage = Passage(source, topic.titles[level], f'{split}/{index}/{position}', position+1,
                                  f'Procedimento fictício para {family}. {topic.passages[level]}')
                passages.append(passage)
            questions = [[(f'Na {family}, {TOPICS[t].questions[level][phrase]}', position)
                          for position, t in enumerate(order)] for phrase in range(3)]
            records[family] = (passages, questions)
        by_split[split] = records
    return by_split


@torch.inference_mode()
def encode(model, texts):
    vectors = {}
    ordered = sorted(set(texts), key=lambda text: len(text.encode()))
    for start in range(0, len(ordered), 12):
        group = ordered[start:start+12]
        x, y = tensors([(text, 'X') for text in group], 'cpu')
        states = model.embedding(x)
        for block in model.blocks:
            states = block(states)
        states = model.norm(states)
        for index, text in enumerate(group):
            end = int(y[index].ne(-100).nonzero()[0]) + 1
            vectors[text] = F.normalize(states[index, :end].mean(0), dim=0)
    return vectors


def passage_text(passage):
    return f'{passage.title}\n{passage.text}'


def retrieval_vectors(model, data):
    texts = [text for passages, request_groups in data.values()
             for text in [*(passage_text(p) for p in passages), *(q for group in request_groups for q, _ in group)]]
    return encode(model, texts)


def encode_data(model, data, vectors=None):
    if vectors is None:
        vectors = retrieval_vectors(model, data)
    encoded = {}
    for name, (passages, variants) in data.items():
        texts = [passage_text(p) for p in passages]
        ranked = []
        for group in variants:
            query_features, expected = [], []
            target_sources = torch.tensor([p.source == 'obsidian' for p in passages])
            for phrase, label in group:
                query = _words(phrase)
                lexical = []
                for p in passages:
                    common = len(query & _words(p.text))
                    title = len(query & _words(p.title))
                    lexical.append(torch.tensor([common/max(len(query), 1), title/max(len(query), 1)]))
                vector = vectors[phrase]
                query_features.append(torch.stack([torch.cat((vector*vectors[text], stats, (vector-vectors[text]).abs()))
                                                   for text, stats in zip(texts, lexical)]))
                expected.append(label)
            ranked.append((torch.stack(query_features), target_sources, torch.tensor(expected)))
        encoded[name] = ranked
    return encoded


class Ranker(nn.Module):
    def __init__(self, width, channels, separate_sources):
        super().__init__()
        self.project = nn.Linear(width, channels, bias=False)
        self.out = nn.Linear(channels, 1, bias=False)
        self.separate_sources = separate_sources

    def forward(self, vectors, source):
        hidden = F.gelu(self.project(vectors))
        if self.separate_sources:
            left, right = hidden.chunk(2, dim=-1)
            is_obsidian = source.view(1, -1, 1)
            hidden = torch.cat((left.masked_fill(~is_obsidian, 0), right.masked_fill(is_obsidian, 0)), dim=-1)
        return self.out(hidden).squeeze(-1)


def update(ranker, data, rate):
    vectors, sources, expected = data
    scores = ranker(vectors, sources)
    loss = F.cross_entropy(scores, expected)
    gradients = torch.autograd.grad(loss, tuple(ranker.parameters()))
    with torch.no_grad():
        for param, gradient in zip(ranker.parameters(), gradients):
            param.sub_(gradient, alpha=rate)


def train(data, width, rounds, seed, split):
    torch.manual_seed(seed)
    sequential = Ranker(width, 24, split)
    reptile = deepcopy(sequential)
    rng = random.Random(seed)
    for _ in range(rounds):
        outcomes = []
        for family in rng.sample(sorted(data), 2):
            fast = deepcopy(reptile)
            for phase in rng.sample(range(2), 2):
                batch = data[family][phase]
                update(sequential, batch, 1.0)
                update(fast, batch, 1.0)
            outcomes.append(fast)
        with torch.no_grad():
            for param, values in zip(reptile.parameters(), zip(*(fn.parameters() for fn in outcomes))):
                param.lerp_(torch.stack(values).mean(0), .7)
    return {'sequential': sequential, 'reptile': reptile}


@torch.no_grad()
def accuracy(ranker, batch):
    features, sources, expected = batch
    order = ranker(features, sources).argsort(dim=1, descending=True)
    correct_rank = order.eq(expected[:, None]).nonzero()[:, 1]
    return {'correct': int((correct_rank == 0).sum()), 'total': len(expected),
            'mrr': float((1/(correct_rank + 1)).mean())}


def adaptation(before, family, dose, rate):
    updated = deepcopy(before)
    features, sources, expected = family[0]
    if dose:
        update(updated, (features[:dose], sources, expected[:dose]), rate)
    return updated


def choose(before, calibration, previously_known):
    old = {name: accuracy(before, data[2])['correct'] for name, data in previously_known.items()}
    tested = []
    for dose, rate in ((0, 0.), (4, .4), (4, 1.2), (8, .4), (8, 1.2)):
        hits, reciprocal_ranks, retention = [], [], []
        for family in calibration.values():
            candidate = adaptation(before, family, dose, rate)
            result = accuracy(candidate, family[1])
            hits.append(result['correct'])
            reciprocal_ranks.append(result['mrr'])
            retention.append(min(accuracy(candidate, records[2])['correct'] - old[name]
                                 for name, records in previously_known.items()))
        tested.append({'shots': dose, 'rate': rate, 'correct': sum(hits), 'mrr': sum(reciprocal_ranks)/len(hits),
                       'worst_old_change': min(retention)})
    chosen = max((row for row in tested if row['worst_old_change'] >= 0),
                 key=lambda row: (row['correct'], row['mrr'], -row['shots']))
    return chosen, tested


def compare(parent, adapter, output, rounds):
    output.mkdir(parents=True, exist_ok=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).eval()
    fixtures = collection()
    datasets = {split: encode_data(model, cases) for split, cases in fixtures.items()}
    print('RETRIEVAL FEATURES', {name: len(blocks) for name, blocks in datasets.items()}, flush=True)
    report = {'scope': 'Fictional Obsidian notes and exported GPS procedure excerpts. No production sources.',
              'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter), 'cases': {}, 'arms': {},
              'training_updates_per_arm': 4*rounds, 'lexical': {}}
    for split, families in fixtures.items():
        report['cases'][split] = {name: {'passages': [asdict(p) for p in passages], 'queries': queries}
                                  for name, (passages, queries) in families.items()}
    for name, (passages, queries) in fixtures['test'].items():
        scores = []
        for question, expected in queries[2]:
            top = search(question, passages, 1)
            scores.append(bool(top and top[0]['reference'] == passages[expected].reference))
        report['lexical'][name] = {'correct': sum(scores), 'total': len(scores)}
    write_report(output/'report.json', report)
    training, calibration, held_out = (datasets[name] for name in ('train', 'validation', 'test'))
    width = next(iter(training.values()))[0][0].shape[-1]
    for split_by_source in (False, True):
        for seed in (821, 823, 839):
            two = train(training, width, rounds, seed, split_by_source)
            for method, baseline in two.items():
                name = f"{'split' if split_by_source else 'shared'}_{method}_{seed}"
                choice, trials = choose(baseline, calibration, training)
                old = {family: accuracy(baseline, rows[2]) for family, rows in training.items()}
                results, drops = {}, Counter()
                for family, rows in held_out.items():
                    candidate = adaptation(baseline, rows, choice['shots'], choice['rate'])
                    results[family] = {'before': accuracy(baseline, rows[2]), 'after': accuracy(candidate, rows[2])}
                    retained = {key: accuracy(candidate, batch[2])['correct'] for key, batch in training.items()}
                    for domain, matched in retained.items():
                        drops[domain] = max(drops[domain], old[domain]['correct'] - matched)
                path = output/f'{name}.pt'
                torch.save({'state': baseline.state_dict(), 'dose': (choice['shots'], choice['rate']),
                            'separate_sources': split_by_source, 'base_sha256': report['base_sha256'],
                            'width': width, 'channels': 24}, path)
                report['arms'][name] = {'chosen': choice, 'calibration': trials, 'reserved': results,
                                       'forgetting_by_training_family': dict(drops), 'sha256': file_hash(path),
                                       'trainable': sum(weight.numel() for weight in baseline.parameters())}
                print('RETRIEVAL RESERVE', name, choice['shots'],
                      [sum(rows[phase]['correct'] for rows in results.values()) for phase in ('before', 'after')],
                      'max old loss', max(drops.values()), flush=True)
                write_report(output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--rounds', type=int, default=80)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if min(args.rounds, args.threads) < 1:
        parser.error('Choose positive compute budgets')
    torch.set_num_threads(args.threads)
    compare(args.parent, args.adapter, args.output, args.rounds)

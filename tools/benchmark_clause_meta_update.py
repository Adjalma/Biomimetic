"""Compare fixed and learned adaptation rates for an isolated Kuma clause router."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_clauses import CLAUSE_ROUTES
from kuma_native.contract_conversation import SELECTOR_LOGIT_SCALE
from kuma_native.long_training import file_hash
from tools.benchmark_clause_evolution import TRAIN, FAMILIES, tasks, calibration_scores
from tools.kuma_contract_chat import open_clause_correction
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import write_report


SUPPORT = {
    'P': ('Que prazo de quitação da nota segue a liquidação?', 'Qual intervalo está previsto para o órgão efetuar o pagamento?'),
    'V': ('Qual período de vigência conta da assinatura?', 'Por quantos meses o contrato segue em vigor?'),
    'G': ('O que rege a garantia mínima depois de instalar os bens?', 'Que prazo de garantia a contratada deverá fornecer?'),
    'T': ('Como o fiscal recebe inicialmente o material?', 'Qual registro é exigido no ateste provisório?'),
    'R': ('Quem formaliza o aceite definitivo e sob quais condições?', 'Quando a fiscalização encerra a conferência dos serviços?'),
    'TR': ('O que difere entre os recebimentos provisório e definitivo?', 'Descreva os dois termos da fiscalização, inicial e final.'),
    '': ('A fatura anterior foi quitada na semana passada?', 'Quem é dono da empresa e que sanção ela recebeu?'),
}
UNSEEN = {
    'P': ('Qual a janela para repassar o valor da nota uma vez liquidada?', 'Registro liquidado. Quantos dias até a quitação prevista?'),
    'V': ('O vínculo contratual dura quanto tempo desde que foi formalizado?', 'Qual a data de partida e a duração inicial do instrumento?'),
    'G': ('Se o item vier sem período expresso, qual cobertura vale a partir da instalação?', 'Em que momento inicia a cobertura técnica mínima do objeto?'),
    'T': ('Que ateste preliminar acompanha a chegada do objeto?', 'Quem cuida da primeira conferência antes da aprovação final?'),
    'R': ('Que condições da verificação permitem encerrar o aceite de forma definitiva?', 'Qual é a formalidade usada na conclusão da conferência do objeto?'),
    'TR': ('Quais etapas separam a conferência da chegada e a oficialização da entrega?', 'Explique o ateste de entrada e o de encerramento, por favor.'),
    '': ('Qual empresa já recebeu a última parcela depositada ontem?', 'O fornecedor já foi penalizado por esse contrato este mês?'),
}
HELD = ('conferência de cenários', 'transporte de maquetes', 'classificação de mapas', 'inspeção de estantes')


def weights(model):
    return [p for p in model.parameters() if p.requires_grad]


def gradient(model, data):
    x, y = data
    value = F.cross_entropy(model(x)*SELECTOR_LOGIT_SCALE, y)
    return torch.autograd.grad(value, weights(model))


@torch.no_grad()
def step(model, gradients, rates):
    for param, update, rate in zip(weights(model), gradients, rates, strict=True):
        param.sub_(rate*update)


def learn(start, encoded, method, count, seed):
    rng = random.Random(seed)
    model = deepcopy(start)
    log_rates = torch.full((len(weights(model)),), -1.90)
    for _ in range(count):
        centers, outer, rate_changes = [], [], []
        for family in rng.sample(sorted(encoded), 2):
            first, second = rng.sample(range(len(encoded[family])), 2)
            support, query = encoded[family][first], encoded[family][second]
            fast = model if method == 'sequential' else deepcopy(model)
            direction = gradient(fast, support)
            step(fast, direction, log_rates.exp())
            query_direction = gradient(fast, query)
            if method in ('sequential', 'reptile'):
                step(fast, query_direction, log_rates.exp())
                if method == 'reptile':
                    centers.append(state(weights(fast)))
            else:
                outer.append(query_direction)
                rate_changes.append(torch.stack([(a*b).sum() for a, b in zip(direction, query_direction, strict=True)]))
        if centers:
            restore(weights(model), [now.lerp(torch.stack(values).mean(0), .7)
                                     for now, values in zip(weights(model), zip(*centers, strict=True), strict=True)])
        if outer:
            average = [torch.stack(each).mean(0) for each in zip(*outer, strict=True)]
            step(model, average, [.15] * len(average))
            if method == 'learned_rates':
                aligned = torch.stack(rate_changes).mean(0)
                log_rates.add_((log_rates.exp()*aligned).clamp(-1., 1.), alpha=.28).clamp_(-4.6, -0.70)
    return model, log_rates.exp().tolist()


def evaluate(reference, initial, support, queries, threshold, rates):
    result = {}
    for name, (query_a, query_b) in queries.items():
        metrics = []
        adaptive = deepcopy(initial)
        for shots in (0, 7, 14):
            if shots:
                batch = support[name][shots//7 - 1]
                step(adaptive, gradient(adaptive, batch), rates)
            samples = [calibration_scores(reference, adaptive, cases, threshold) for cases in (query_a, query_b)]
            metrics.append({'support': shots, 'correct': sum(a for a, _ in samples), 'errors': sum(b for _, b in samples),
                            'cases': len(query_a[1]) + len(query_b[1])})
        result[name] = metrics
    return result


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    profile = json.loads(args.profile.read_text())
    paths = {role: args.root/profile['artifacts'][role]['path'] for role in ('parent', 'encoder', 'clause_router')}
    for role, path in paths.items():
        if file_hash(path) != profile['artifacts'][role]['sha256']:
            raise ValueError(f'Weights changed for {role}')
    saved = torch.load(paths['clause_router'], weights_only=True, map_location='cpu')
    base = nn.Linear(saved['weights']['weight'].shape[1], len(CLAUSE_ROUTES)).eval()
    base.load_state_dict(saved['weights'], strict=True)
    threshold = float(saved['threshold'])
    candidate = open_clause_correction(args.candidate, args.decision, base, paths['clause_router'])
    candidate.project.requires_grad_(True)
    candidate.out.requires_grad_(True)
    encoder = load_question_encoder(paths['parent'], paths['encoder'])
    training = tasks(encoder, TRAIN, FAMILIES)
    support = tasks(encoder, SUPPORT, HELD)
    queries = tasks(encoder, UNSEEN, HELD)
    report = {'scope': 'Fictional new contract phrasing and families. The reference selector is frozen.',
              'candidate_sha256': file_hash(args.candidate), 'budget_backward_per_method': 4*args.episodes,
              'held_families': list(HELD), 'methods': {}}
    for method in ('sequential', 'reptile', 'fomaml', 'learned_rates'):
        adapted, rates = learn(candidate, training, method, args.episodes, 77113)
        results = evaluate(base, adapted, support, queries, threshold, rates)
        totals = [{'support': dose, 'correct': sum(row[index]['correct'] for row in results.values()),
                   'errors': sum(row[index]['errors'] for row in results.values()),
                   'cases': sum(row[index]['cases'] for row in results.values())} for index, dose in enumerate((0, 7, 14))]
        report['methods'][method] = {'rates': rates, 'totals': totals, 'by_family': results}
        print('META CLAUSE RATES', method, rates, totals, flush=True)
        write_report(args.output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('root', 'profile', 'candidate', 'decision', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--episodes', type=int, default=70)
    args = parser.parse_args()
    if args.episodes < 1:
        parser.error('Choose a positive episode budget')
    torch.set_num_threads(1)
    run(args)

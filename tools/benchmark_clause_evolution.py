"""Evolve a small clause-routing residual and measure few-shot transfer and retention."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.clause_correction import ClauseCorrection
from kuma_native.contract_clauses import CLAUSE_ROUTES
from kuma_native.contract_conversation import SELECTOR_LOGIT_SCALE
from kuma_native.long_training import file_hash
from kuma_native.question_selector import lexical_features
from kuma_native.research_sources import Passage
from tools.benchmark_public_clause_routing import choose_clause
from tools.train_contract_selector_gpu import encode_batch, load_question_encoder
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import write_report


TRAIN = {
    'P': ('De quanto tempo disponho para quitar a fatura depois de liquidá-la?',
          'Qual evento faz começar a contagem até a quitação da fatura?',
          'Quanto pode demorar para a administração pagar a nota liquidada?'),
    'V': ('Por quanto tempo o ajuste permanece válido desde a assinatura?',
          'Quando começa a duração do vínculo e quando ela termina?',
          'Qual período de validade da contratação está escrito na minuta?'),
    'G': ('Qual cobertura mínima se aplica aos bens quando o item é omisso?',
          'A cobertura do fabricante vale por quanto tempo após a instalação?',
          'O que prevalece se a garantia de fábrica durar mais?'),
    'T': ('Como o fiscal registra a entrega na primeira etapa, ainda provisória?',
          'Que comprovante acompanha a conferência inicial dos bens?',
          'Quem recebe provisoriamente e que termo deve registrar?'),
    'R': ('O que o fiscal confere para encerrar o aceite em definitivo?',
          'Que checagens de qualidade são exigidas para aprovar o recebimento final?',
          'Como a equipe conclui o recebimento depois da checagem inicial?'),
    'TR': ('Qual diferença entre o termo inicial e a confirmação do recebimento final?',
           'Pode descrever a primeira conferência e a etapa depois dela?',
           'Quais procedimentos regem o aceite provisório e o definitivo?'),
    '': ('A fatura do mês passado já foi quitada pelo financeiro?',
         'O fiscal já assinou o termo hoje e incluiu o nome do fornecedor?',
         'Qual valor unitário foi efetivamente pago e qual sanção foi aplicada?'),
}
CALIBRATION = {
    'P': ('Qual prazo para quitação que o órgão prevê após liquidar a despesa?',
          'A administração tem quantos dias para pagar a nota depois da etapa de liquidação?'),
    'V': ('Qual marco da assinatura começa a vigência e qual período está previsto?',
          'Em quantos meses termina a validade inicial deste acordo?'),
    'G': ('Se a especificação omitir o período de cobertura, como vale a garantia?',
          'Que intervalo de cobertura técnica é contado a partir da instalação?'),
    'T': ('O que faz o fiscal no primeiro recebimento, ainda sem aceite final?',
          'Na chegada do bem, como deve ser formalizada a etapa preliminar?'),
    'R': ('Quando a equipe confirma em definitivo que o material recebido está correto?',
          'Como devem ser encerradas as verificações para emitir o termo final?'),
    'TR': ('Compare os registros da primeira entrega e da aprovação final.',
           'Como diferem os dois procedimentos, da etapa inicial até a definitiva?'),
    '': ('A garantia já foi acionada por esta contratada na semana passada?',
         'Qual recibo comprova que já fizeram o pagamento deste mês?'),
}
FAMILIES = ('guarda de pranchas', 'manutenção de projetores', 'limpeza de acervo', 'montagem de escaninhos',
            'fornecimento de caixas', 'pesagem de instrumentos')
NEW_FAMILIES = ('locação de vitrines', 'organização de catalogação', 'checagem de grades', 'instalação de lonas')
NEGATIVE = (
    'A administração já fez o pagamento desta fatura ontem?',
    'O termo definitivo foi assinado de fato no mês passado?',
)


@torch.no_grad()
def encode(model, questions):
    rows = []
    for start in range(0, len(questions), 12):
        batch = questions[start:start+12]
        rows.append(torch.cat((encode_batch(model, batch), torch.stack([lexical_features(q) for q in batch])), dim=1))
    return torch.cat(rows)


def tasks(encoder, templates, families):
    result = {}
    for family in families:
        lessons = []
        for question_idx in range(len(templates['P'])):
            phrases = [f'Num contrato fictício de {family}, {templates[route][question_idx]}' for route in CLAUSE_ROUTES]
            lessons.append((encode(encoder, phrases), torch.arange(len(phrases))))
        result[family] = lessons
    return result


def update(model, batch, learning_rate):
    x, y = batch
    params = [p for p in model.parameters() if p.requires_grad]
    value = F.cross_entropy(model(x)*SELECTOR_LOGIT_SCALE, y)
    gradients = torch.autograd.grad(value, params)
    with torch.no_grad():
        for param, grad in zip(params, gradients, strict=True):
            param.sub_(grad, alpha=learning_rate)


def train(candidate, families, episodes, method):
    rng = random.Random(39971)
    parameters = [p for p in candidate.parameters() if p.requires_grad]
    for _ in range(episodes):
        center = state(parameters)
        revised = []
        for name in rng.sample(sorted(families), 2):
            if method == 'reptile':
                restore(parameters, center)
            for index in rng.sample(range(3), 2):
                update(candidate, families[name][index], .35)
            if method == 'reptile':
                revised.append(state(parameters))
        if revised:
            restore(parameters, [start.lerp(torch.stack(end).mean(0), .7)
                                 for start, end in zip(center, zip(*revised, strict=True), strict=True)])


@torch.inference_mode()
def predict(logits, threshold):
    confidence, predicted = (logits*SELECTOR_LOGIT_SCALE).softmax(1).max(1)
    return predicted.masked_fill(confidence < threshold, len(CLAUSE_ROUTES)-1)


@torch.no_grad()
def calibration_scores(parent, candidate, query, threshold):
    x, expected = query
    before = predict(parent(x), threshold)
    after = predict(candidate(x), threshold)
    proposed = torch.where(before.eq(len(CLAUSE_ROUTES)-1), after, before)
    return (int(proposed.eq(expected).sum()), int((proposed.ne(expected) & proposed.ne(len(CLAUSE_ROUTES)-1)).sum()))


def measure(parent, candidate, families, threshold):
    before, after, errors_before, errors_after = 0, 0, 0, 0
    for shots, query in families.values():
        score, errors = calibration_scores(parent, candidate, query, threshold)
        before += score
        errors_before += errors
        seen = deepcopy(candidate)
        update(seen, shots, .30)
        score, errors = calibration_scores(parent, seen, query, threshold)
        after += score
        errors_after += errors
    return {'before': before, 'after': after, 'errors_before': errors_before, 'errors_after': errors_after}


@torch.no_grad()
def public_score(question, passages, parent, candidate, vector, threshold):
    initial = choose_clause(question, passages, parent(vector), threshold)
    proposed = choose_clause(question, passages, candidate(vector), threshold)
    accepted = initial['picked'] if initial['picked'] is not None else proposed['picked']
    return {'base': initial, 'candidate': proposed, 'final': accepted}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    profile = json.loads(args.profile.read_text())
    paths = {role: args.root/profile['artifacts'][role]['path'] for role in ('parent', 'encoder', 'clause_router')}
    for role, path in paths.items():
        if file_hash(path) != profile['artifacts'][role]['sha256']:
            raise ValueError(f'Weights changed for {role}')
    checkpoint = torch.load(paths['clause_router'], weights_only=True, map_location='cpu')
    if checkpoint['routes'] != CLAUSE_ROUTES or checkpoint['gate_passed'] is not True:
        raise ValueError('Unsupported clause profile')
    parent = nn.Linear(checkpoint['weights']['weight'].shape[1], len(CLAUSE_ROUTES)).eval()
    parent.load_state_dict(checkpoint['weights'], strict=True)
    parent.requires_grad_(False)
    threshold = float(checkpoint['threshold'])
    encoder = load_question_encoder(paths['parent'], paths['encoder']).eval()
    training = tasks(encoder, TRAIN, FAMILIES)
    calibration = tasks(encoder, CALIBRATION, NEW_FAMILIES)
    parent_validation = [calibration_scores(parent, parent, query, threshold) for _, query in calibration.values()]
    baseline = {'correct': sum(s for s, _ in parent_validation), 'errors': sum(e for _, e in parent_validation)}
    report = {'scope': 'Episodic training on fictional contract questions. Reserved reference choices come from official PNCP clauses.',
              'router_sha256': file_hash(paths['clause_router']), 'baseline': baseline, 'seed': 5921,
              'updates_per_candidate': 4*args.episodes, 'generations': []}
    parent_candidate = None
    best = None
    for generation in range(3):
        candidates = []
        sizes = (4, 8, 12) if generation == 0 else sorted({max(4, parent_candidate.project.out_features-4),
                                                            parent_candidate.project.out_features,
                                                            min(16, parent_candidate.project.out_features+4)})
        for width in sizes:
            for method in ('sequential', 'reptile'):
                torch.manual_seed(5921)
                candidate = ClauseCorrection(parent, width).eval()
                if parent_candidate is not None:
                    candidate.inherit(parent_candidate)
                train(candidate, training, args.episodes, method)
                summary = {'width': width, 'method': method, 'score': measure(parent, candidate, calibration, threshold),
                           'parameters': sum(p.numel() for p in candidate.parameters() if p.requires_grad)}
                candidates.append((summary, candidate))
        choice, parent_candidate = max(candidates, key=lambda item: (
            item[0]['score']['errors_before'] <= baseline['errors'],
            item[0]['score']['errors_after'] <= baseline['errors'],
            item[0]['score']['before'], item[0]['score']['after'], -item[0]['parameters']))
        report['generations'].append({'population': [row for row, _ in candidates], 'calibration_best': choice})
        if (choice['score']['before'] > baseline['correct'] and choice['score']['errors_before'] <= baseline['errors']
                and (best is None or choice['score']['before'] > best[0]['score']['before'])):
            best = choice, deepcopy(parent_candidate)
        print('CLAUSE EVOLUTION', generation+1, choice, flush=True)
        write_report(args.output/'report.json', report)
    chosen, selected = best if best is not None else (None, parent)
    report['chosen'] = chosen
    evidence = json.loads(args.public.read_text())['cases']
    requests = [(key, row['question'], row['candidates'], row['expected']['reference']) for key, row in evidence.items()]
    cases = list(evidence.values())
    requests.extend((f'absent/{index}', question, cases[index*3]['candidates'], None) for index, question in enumerate(NEGATIVE))
    vectors = encode(encoder, [q for _, q, _, _ in requests])
    reserved = {}
    for (key, question, clauses, expected), vector in zip(requests, vectors, strict=True):
        summary = public_score(question, [Passage(**entry) for entry in clauses], parent, selected, vector, threshold)
        reserved[key] = {'question': question, 'expected': expected, **summary}
    report['reserved'] = reserved
    report['strict_gain_held_out'] = (
        sum(row['expected'] is not None and row['final'] == row['expected'] for row in reserved.values()) >
        sum(row['expected'] is not None and row['base']['picked'] == row['expected'] for row in reserved.values())
        and all(row['final'] in (None, row['expected']) for row in reserved.values()))
    if chosen is not None:
        path = args.output/'candidate.pt'
        torch.save({'state': selected.state_dict(), 'calibration_choice': chosen, 'router_sha256': report['router_sha256']}, path)
        report['candidate_sha256'] = file_hash(path)
    write_report(args.output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('root', 'profile', 'public', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--episodes', type=int, default=45)
    args = parser.parse_args()
    if args.episodes < 1:
        parser.error('Choose a positive training budget')
    torch.set_num_threads(1)
    run(args)

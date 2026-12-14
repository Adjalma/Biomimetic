"""Compare fixed, sequential and episodic metrics for clause intent recovery."""
import argparse
import json
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_clauses import CLAUSE_ROUTES, asks_execution_status, focus_clause
from kuma_native.contract_conversation import SELECTOR_LOGIT_SCALE
from kuma_native.long_training import file_hash
from tools.benchmark_clause_evolution import CALIBRATION, FAMILIES, TRAIN, encode
from tools.benchmark_clause_meta_update import SUPPORT
from tools.kuma_contract_chat import open_clause_correction
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_procedure_staircase import write_report


OTHER = len(CLAUSE_ROUTES) - 1
EXAMPLES = {
    'P': ('Qual é o intervalo até o desembolso após o ateste da fatura?',
          'Qual janela de repasse consta da cláusula sobre a nota liquidada?',
          'Em quantos dias vence a obrigação de quitar a medição já liquidada?'),
    'V': ('Que intervalo de validade do vínculo se abre com a assinatura?',
          'Qual duração se atribui ao contrato a partir da assinatura do instrumento?',
          'Por quanto tempo perdura o compromisso contratual depois da formalização?'),
    'G': ('Após a instalação, quanto tempo vale a proteção técnica do objeto?',
          'Que duração tem o compromisso de garantia a partir da entrega?',
          'Qual cobertura dos bens prevalece se o fabricante oferecer prazo diferente?'),
    'T': ('Na entrada do bem, como a fiscalização registra a conferência preliminar?',
          'Antes da confirmação final, o que vale como recebimento inicial?',
          'Que documento se usa para atestar provisoriamente a chegada dos materiais?'),
    'R': ('Depois da conferência inicial, como é formalizado de modo definitivo o aceite?',
          'Que verificação fecha o recebimento da entrega em caráter definitivo?',
          'Qual ato da fiscalização encerra a verificação da conformidade?'),
    'TR': ('Como diferem o primeiro termo de recebimento e o documento conclusivo?',
           'Explique a distinção entre registrar a chegada e encerrar o recebimento.',
           'Compare a conferência inicial da entrega com a confirmação definitiva.'),
    '': ('Quantas peças estão previstas na linha correspondente da PPU?',
         'Qual prova de aceite vale para o item 3 da especificação?',
         'Em que data houve o depósito da parcela anterior?'),
}
CALIBRATION_EXTRA = {
    'P': ('Que prazo de desembolso começa quando a cobrança é liquidada?',),
    'V': ('Que período do instrumento é contado a partir da assinatura?',),
    'G': ('A obrigação de substituir o produto dura quanto após a entrega?',),
    'T': ('Que registro guarda a primeira conferência na chegada dos itens?',),
    'R': ('Onde é registrado o aceite ao terminar a verificação definitiva?',),
    'TR': ('Comente o recebimento em suas duas etapas, a chegada e a conclusão.',),
    '': ('Que registro comprova o aceite do item 1.1?',),
}
THRESHOLDS = (.50, .58, .66, .74, .82, .90, .97)


def bank(encoder, variants, families=()):
    rows = [[question for variant in variants for question in variant[route]] for route in CLAUSE_ROUTES]
    if families:
        rows = [[f'Em um contrato fictício de {family}, {question}' for family in families for question in row]
                for row in rows]
    return encode(encoder, [question for row in rows for question in row]).reshape(len(rows), len(rows[0]), -1)


def matrix(encoder, variants, families=()):
    rows = [(route, f'Na contratação fictícia de {family}, {question}' if family else question)
            for route in CLAUSE_ROUTES for variant in variants for question in variant[route]
            for family in (families or ('',))]
    return rows, encode(encoder, [question for _, question in rows])


def heldout(path):
    suite = json.loads(path.read_bytes())
    rows = []
    for document in suite['contracts']:
        for turn in document['turns']:
            route = turn['expected'].get('route', '')
            if turn['expected'].get('review', '').startswith('gps_'):
                continue
            rows.append((f"{document['key']}/{turn['id']}", route if route in CLAUSE_ROUTES else '',
                         turn['question']))
    return rows


def embedding(x, projection):
    original = F.normalize(x, dim=-1)
    if projection is None:
        return original
    extra = F.normalize(projection(x), dim=-1)
    return F.normalize(torch.cat((original, .70 * extra), dim=-1), dim=-1)


def prototypes(support, query, projection):
    center = F.normalize(embedding(support, projection).mean(dim=1), dim=-1)
    return 15 * embedding(query, projection) @ center.T


def learn(x, width, updates, *, episodic, seed):
    torch.manual_seed(seed)
    projection = nn.Linear(x.shape[-1], width, bias=False)
    optimizer = torch.optim.AdamW(projection.parameters(), lr=.004)
    generator = torch.Generator().manual_seed(1229)
    labels = torch.arange(x.shape[0]).repeat_interleave(2)
    for _ in range(updates):
        order = torch.rand(x.shape[:2], generator=generator).argsort(1)
        query = x.gather(1, order[:, :2, None].expand(-1, -1, x.shape[-1]))
        n = 1 if episodic else x.shape[1] - 2
        indices = order[:, 2:2+n, None].expand(-1, -1, x.shape[-1])
        support = x.gather(1, indices)
        logits = prototypes(support, query.flatten(0, 1), projection)
        value = F.cross_entropy(logits, labels)
        optimizer.zero_grad(set_to_none=True)
        value.backward()
        optimizer.step()
    return projection.eval()


def predict(logits, questions, threshold, *, normalize=True):
    confidence, index = (logits.softmax(-1) if normalize else logits).max(-1)
    result = []
    for hit, position, question in zip(confidence, index, questions, strict=True):
        route = CLAUSE_ROUTES[int(position)]
        result.append(focus_clause(question, route) if hit >= threshold and not asks_execution_status(question) else '')
    return result


def final_routes(original, alternate):
    return [old if old else new for old, new in zip(original, alternate, strict=True)]


def stats(expected, predicted):
    return {'verified': sum(a == b for a, b in zip(expected, predicted, strict=True)),
            'unsupported': sum(bool(b) and a != b for a, b in zip(expected, predicted, strict=True)),
            'cases': len(expected)}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    profile = json.loads(args.profile.read_bytes())
    roles = {role: Path(profile['artifacts'][role]['path'])
             for role in ('parent', 'encoder', 'clause_router', 'clause_correction')}
    for role, resource in roles.items():
        if file_hash(resource) != profile['artifacts'][role]['sha256']:
            raise ValueError(f'Changed artifact: {role}')
    saved = torch.load(roles['clause_router'], map_location='cpu', weights_only=True)
    reference = nn.Linear(saved['weights']['weight'].shape[1], len(CLAUSE_ROUTES))
    reference.load_state_dict(saved['weights'], strict=True)
    reference.requires_grad_(False)
    correction = open_clause_correction(roles['clause_correction'],
                                        Path(profile['clause_correction_arguments']['decision']),
                                        reference, roles['clause_router'])
    encoder = load_question_encoder(roles['parent'], roles['encoder']).eval()
    train = bank(encoder, (TRAIN, EXAMPLES), FAMILIES)
    support = bank(encoder, (SUPPORT,))
    calibrate, cal = matrix(encoder, (CALIBRATION, CALIBRATION_EXTRA),
                            ('locação de prateleiras', 'montagem de arquivos'))
    reserved = heldout(args.suite)
    questions = [question for _, _, question in reserved]
    test = encode(encoder, questions)
    cal_questions = [question for _, question in calibrate]
    cal_expected = [route for route, _ in calibrate]
    expected = [route for _, route, _ in reserved]

    def original(x, phrases):
        scale = SELECTOR_LOGIT_SCALE
        old = predict(reference(x)*scale, phrases, float(saved['threshold']))
        extended = predict(correction(x)*scale, phrases, float(saved['threshold']))
        return final_routes(old, extended)

    old_cal = original(cal, cal_questions)
    old_test = original(test, questions)
    baseline = stats(cal_expected, old_cal)
    report = {'suite_sha256': file_hash(args.suite), 'profile_sha256': file_hash(args.profile),
              'train_examples': train.shape[0] * train.shape[1],
              'architecture_trainable': 'Projection residual on the frozen 198M question representation',
              'updates': args.updates, 'baseline_calibration': baseline, 'baseline_reserved': stats(expected, old_test),
              'candidates': []}
    candidates = [(0, 'frozen', None)]
    for width in (8, 16, 32):
        for kind in ('sequential', 'episodic'):
            projection = learn(train, width, args.updates, episodic=kind == 'episodic', seed=2841)
            candidates.append((width, kind, projection))
    choices = []
    for width, method, projection in candidates:
        for shots in (1, 2):
            cal_logits = prototypes(support[:, :shots], cal, projection)
            settings = []
            for threshold in THRESHOLDS:
                routed = final_routes(old_cal, predict(cal_logits, cal_questions, threshold))
                score = stats(cal_expected, routed)
                settings.append({'threshold': threshold, **score})
            best = max(settings, key=lambda x: (
                x['unsupported'] <= baseline['unsupported'], x['verified'], -x['unsupported'], x['threshold']))
            logits = prototypes(support[:, :shots], test, projection)
            alternate = predict(logits, questions, best['threshold'])
            routes = final_routes(old_test, alternate)
            record = {'width': width, 'method': method, 'support_per_role': shots, 'calibration': best,
                      'reserved': stats(expected, routes),
                      'details': {key: {'expected': gold, 'original': old, 'proposal': prop, 'final': route}
                                  for (key, gold, _), old, prop, route
                                  in zip(reserved, old_test, alternate, routes, strict=True)}}
            report['candidates'].append(record)
            choices.append((record, projection, shots))
            print(method, width, shots, best, record['reserved'], flush=True)
    picked, model, shots = max(choices, key=lambda item: (
        item[0]['calibration']['unsupported'] <= baseline['unsupported'],
        item[0]['calibration']['verified'], -item[0]['calibration']['unsupported'],
        -item[0]['width'], -item[2]))
    report['selection'] = {key: value for key, value in picked.items() if key != 'details'}
    if picked['calibration']['verified'] > baseline['verified']:
        weights = args.output/'candidate.pt'
        torch.save({'projection': model.state_dict() if model is not None else None,
                    'support': support[:, :shots], 'selection': report['selection'],
                    'profile_sha256': report['profile_sha256']}, weights)
        report['candidate_sha256'] = file_hash(weights)
    write_report(args.output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('profile', 'suite', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--updates', type=int, default=220)
    args = parser.parse_args()
    if args.updates < 1:
        parser.error('Choose a positive update count')
    torch.set_num_threads(1)
    run(args)

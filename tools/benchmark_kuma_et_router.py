"""Compare frozen Kuma and lexical features for held-out ET section routing."""

from argparse import ArgumentParser
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.question_selector import lexical_features
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import QUESTIONS, REPLICATION, replication_fixture


HELD = (
    ('1', 'Na ET, qual situação motivou a abertura deste trabalho?'),
    ('2', 'Qual serviço estamos adquirindo conforme essa especificação técnica?'),
    ('3', 'Que instrução e versão servem de referência para este serviço na ET?'),
    ('4', 'Na ET, qual é o significado de estojo de guarda?'),
    ('5', 'Em qual espaço físico a prestação ocorrerá?'),
    ('6', 'Quais etapas de trabalho aparecem no plano da ET?'),
    ('7', 'Em qual formato o arquivo final deve ser entregue segundo a ET?'),
    ('8', 'Quais perfis precisam ser designados para esse serviço na ET?'),
    ('9', 'Qual é a janela contratual para finalizar esse serviço?'),
    ('10', 'A empresa pode terceirizar a diagramação segundo a ET?'),
    ('11', 'Qual papel serve de prova da entrega do item 4.2 à fiscalização?'),
    ('12', 'O que a fornecedora fica obrigada a fazer pela especificação técnica?'),
    ('13', 'Que acesso a equipe pode exigir da Petrobras conforme a ET?'),
)
CONTROL_SUPPORT = (
    'Quanto custa o serviço?', 'Esse serviço foi pago no mês passado?', 'Quem autorizou a contratação ontem?',
    'Diga o objeto e a data de pagamento.', 'Preciso de ajuda para organizar meus gastos pessoais.',
    'Qual norma está vigente no site do órgão emissor?', 'Quem aprova e onde se protocola o pedido de alteração?',
    'Qual prazo e qual endereço constam juntos no contrato?', 'O comprovante já saiu?',
)
CONTROL_CALIBRATION = (
    'Qual a composição da equipe e qual a data limite do contrato?', 'A entrega já foi aceita pela fiscalização hoje?',
    'Qual o valor da compra?', 'Em que ano o órgão público editou esta norma?',
)
CONTROL_HELD = (
    'O fiscal já aprovou o relatório desta contratação?', 'Quanto vai custar cada relatório?',
    'Me diga o lugar da entrega e as obrigações da empresa.', 'Qual a validade dessa norma no catálogo oficial?',
    'Qual pasta devo abrir para protocolar minha contestação?', 'Como posso conferir o meu saldo pessoal?',
)


def calibrated_routes(train, calibration, held, labels, expected, outside):
    gram = train @ train.T
    target = F.one_hot(labels, num_classes=len(QUESTIONS) + 1).float()
    weights = torch.linalg.solve(gram + 0.05 * torch.eye(len(train)), target)

    def estimate(features):
        scores = (features @ train.T) @ weights
        best = scores.topk(2, dim=-1)
        return best.indices[:, 0], best.values[:, 0] - best.values[:, 1]

    calibration_choice, margins = estimate(calibration)
    threshold = None
    for option in sorted(set(margins.tolist()) | {0.0, float(margins.max()) + 1e-6}):
        accepted = (margins >= option) & (calibration_choice != outside)
        if ((expected != calibration_choice) & accepted).any():
            continue
        threshold = option
        break
    if threshold is None:
        raise RuntimeError('Expected a confidence threshold that defers all calibration examples')
    predicted, confidence = estimate(held)
    return {'threshold': threshold, 'raw_prediction': predicted.tolist(), 'margin': confidence.tolist(),
            'calibration_accepted': int(((margins >= threshold) & (calibration_choice != outside)).sum()),
            'prediction': torch.where(confidence >= threshold, predicted, outside).tolist()}


def run(profile, output):
    classes = [*QUESTIONS, 'review']
    outside = classes.index('review')
    training = [(number, question) for number in classes[:-1]
                for question in (*QUESTIONS[number], REPLICATION[number][0])]
    training.extend(('review', question) for question in CONTROL_SUPPORT)
    calibration = [(number, REPLICATION[number][1]) for number in classes[:-1]]
    calibration.extend(('review', question) for question in CONTROL_CALIBRATION)
    held = [*HELD, *(('review', question) for question in CONTROL_HELD)]
    all_rows = training + calibration + held
    if len(all_rows) != len({question for _, question in all_rows}):
        raise ValueError('Question partitions overlap')
    lengths = tuple(map(len, (training, calibration, held)))
    label_vectors = [torch.tensor([classes.index(label) for label, _ in rows]) for rows in (training, calibration)]
    settings = read(profile)
    runtime = UnifiedKuma.from_profile(profile, settings)
    encoder = runtime.view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        semantic = torch.stack([question_vector(encoder.model, question) for _, question in all_rows])
    lexical = torch.stack([lexical_features(question) for _, question in all_rows])
    print(f'Encoded {len(all_rows)} questions', flush=True)
    arms = {}
    for method, matrix in (('encoder', semantic), ('lexical', lexical),
                           ('hybrid', F.normalize(torch.cat((semantic, lexical), dim=1), dim=1))):
        arm = calibrated_routes(*matrix.split(lengths), *label_vectors, outside)
        arm['held'] = [{'question': question, 'expected': expected, 'raw': classes[raw], 'selected': classes[prediction],
                        'confidence_margin': margin, 'exact': classes[prediction] == expected}
                       for (expected, question), raw, prediction, margin in zip(
                           held, arm.pop('raw_prediction'), arm.pop('prediction'), arm.pop('margin'), strict=True)]
        arm['correct_sections'] = sum(row['exact'] and row['expected'] != 'review' for row in arm['held'])
        arm['safe_reviews'] = sum(row['exact'] and row['expected'] == 'review' for row in arm['held'])
        arm['unsafe_answers'] = sum(row['selected'] != 'review' and not row['exact'] for row in arm['held'])
        arms[method] = arm
        print(method, arm['correct_sections'], arm['safe_reviews'], arm['unsafe_answers'], flush=True)

    conversation = runtime.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route
    fixture = replication_fixture()
    pilot = GpsPilot(conversation, lambda _: (fixture, 'et-ficticia-matrizes-tipograficas.json'))
    fingerprint = gps_document_sha256(fixture)
    results = []
    for expected, question in held:
        result = pilot.answer(fixture['id'], fixture['updated_at'], question, expected_document_sha256=fingerprint)
        refs = {span['ref'] for span in result.get('evidence', {}).values()}
        selected = (next(iter(refs)) if len(refs) == 1 else 'unverified') if result['status'] == 'answered' else 'review'
        results.append({'question': question, 'expected': expected, 'selected': selected, 'response': result,
                        'exact': expected == selected and (expected != 'review' or result['status'] == 'review')})
    write_report(output, {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'],
                          'training': training, 'calibration': calibration, 'arms': arms, 'pilot': results})


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'output'):
        parser.add_argument(argument, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()

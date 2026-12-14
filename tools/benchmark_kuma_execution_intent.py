"""Compare sequential and Reptile training of an execution-intent classifier."""

from argparse import ArgumentParser
from pathlib import Path
import random
import re

import torch
from torch.nn import functional as F

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


# Each family contains paired questions about a completed event and a planned condition.
FAMILIES = {
    'train': {
        'medição': (
            ('Quantos lotes entraram no boletim da medição anterior?', 'Quantos lotes devem entrar em cada boletim?'),
            ('Em que dia o fiscal lançou a última medição?', 'Em que dia o fiscal deve lançar a medição?'),
        ),
        'pagamento': (
            ('Em quantos dias o crédito caiu na conta da empresa?', 'Em quantos dias o crédito deve cair na conta?'),
            ('Quanto transcorreu entre a nota fiscal e o pagamento realizado?', 'Quanto pode transcorrer entre a nota e o pagamento?'),
        ),
        'recebimento': (
            ('Em que local foi formalizado o aceite definitivo?', 'Em que local o aceite definitivo deve ser formalizado?'),
            ('Qual data aparece no termo de recebimento que foi assinado?', 'Qual data deve constar do termo de recebimento?'),
        ),
        'vigência': (
            ('Qual data ficou registrada para o encerramento do contrato?', 'Qual data de encerramento está prevista na minuta?'),
            ('Por quantos meses a administração prorrogou de fato o contrato?', 'Por quantos meses a administração pode prorrogar o contrato?'),
        ),
    },
    'calibration': {
        'vistoria': (
            ('Em que endereço a equipe esteve na vistoria que fez?', 'Em que endereço a equipe deve fazer a vistoria?'),
            ('Quantas horas foram gastas na inspeção anterior?', 'Quantas horas a inspeção pode tomar segundo o plano?'),
        ),
        'instalação': (
            ('Qual prédio recebeu os equipamentos que foram instalados?', 'Qual prédio deve receber os equipamentos a instalar?'),
            ('Quanto tempo a instalação consumiu na operação anterior?', 'Quanto tempo o termo prevê para a instalação?'),
        ),
    },
    'held': {
        'transporte': (
            ('Onde descarregaram as caixas e quanto durou o trajeto?', 'Onde devem descarregar as caixas e qual o prazo do trajeto?'),
            ('Qual foi o intervalo até que os bens chegassem ao destino?', 'Qual é o prazo previsto para os bens chegarem ao destino?'),
            ('Em quantos dias o material chegou e quem recebeu a carga?', 'Em quantos dias o material deve chegar e quem deve receber a carga?'),
        ),
        'devolução': (
            ('Quanto decorreu da coleta à devolução nas instalações?', 'Quanto deve decorrer entre a coleta e a devolução nas instalações?'),
            ('Em que prédio devolveram as peças recolhidas?', 'Em que prédio devem devolver as peças recolhidas?'),
            ('Que tempo a equipe gastou até devolver o acervo?', 'De quanto tempo a equipe dispõe para devolver o acervo?'),
        ),
        'reparo': (
            ('Quanto demorou o conserto e em que oficina ele ocorreu?', 'Quanto pode demorar o conserto e em que oficina deve ocorrer?'),
            ('Qual data aparece no laudo do reparo realizado?', 'Qual data o laudo do reparo deve mencionar?'),
            ('Quantos dias se passaram antes que o equipamento voltasse a funcionar?', 'Quantos dias o termo admite para o equipamento voltar a funcionar?'),
        ),
    },
}
ARMS = ('rules', 'sequential', 'reptile')
READOUTS = ('mean', 'last')
TEMPORAL_CUES = {
    'obligation': r'\b(?:deve\w*|pode\w*|precisa\w*|admite\w*)\b',
    'projection': r'\b(?:prev(?:ê|ist\w*)|prazo|plano|dispõe|a instalar)\b',
    'past_markers': r'\b(?:já|anterior\w*|últim\w*|de fato|efetivamente)\b',
    'past_auxiliaries': r'\b(?:esteve|foi|foram|ficou|voltou)\b',
    'elapsed_time': r'\b(?:durou|levou|gastou|tomou|demorou|consumiu|transcorreu|decorreu|decorreram|se passaram)\b',
    'completed_event': r'\b(?:caiu|lançou|assinou|chegou|chegaram|recebeu|ocorreu|aconteceu|devolveram|descarregaram)\b',
}


def train(tasks, size, *, meta, seed, pair_weight=0.):
    weight = torch.zeros(size, requires_grad=True)
    updates = 0
    for epoch in range(24):
        order = list(tasks)
        random.Random(seed + epoch).shuffle(order)
        anchor = weight.detach().clone()
        endpoints = []
        for features, labels in order:
            if meta:
                with torch.no_grad():
                    weight.copy_(anchor)
            for _ in range(4):
                scores = features @ weight
                loss = F.binary_cross_entropy_with_logits(scores, labels)
                if pair_weight:
                    margins = scores[::2] - scores[1::2]
                    loss = (loss + pair_weight * F.softplus(1 - margins).mean()) / (1 + pair_weight)
                gradient, = torch.autograd.grad(loss, weight)
                with torch.no_grad():
                    weight.sub_(2 * gradient)
                updates += 1
            if meta:
                endpoints.append(weight.detach().clone())
        if meta:
            with torch.no_grad():
                weight.copy_(anchor.lerp(torch.stack(endpoints).mean(0), .7))
    return weight.detach(), updates


def run(profile, public_report, output, *, pair_weight=0., readout=None, temporal=False):
    settings, public = map(read, (profile, public_report))
    if (not public['complete'] or public['promoted'] or not public['public_sources']
            or public['checkpoint_sha256'] != settings['checkpoint_sha256']):
        raise ValueError('Expected the verified public delivery evaluation')
    partitions = {
        split: [(family, text, intent) for family, pairs in groups.items()
                for pair in pairs for text, intent in zip(pair, (True, False), strict=True)]
        for split, groups in FAMILIES.items()
    }
    partitions['public'] = [
        (row['case'], row['question'], row['expected'] == 'execution_evidence_required')
        for row in public['cases']
    ]
    questions = [text for cases in partitions.values() for _, text, _ in cases]
    if len(questions) != len(set(questions)):
        raise ValueError('Intent partitions contain repeated questions')
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role), torch.inference_mode():
        cached = {text: question_vector(encoder.model, text).cpu() for text in questions}
    if readout == 'both':
        report = {'complete': True, 'promoted': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
                  'public_report_sha256': file_hash(public_report), 'representations': {}}
        for part in READOUTS:
            report['representations'][part] = compare(partitions, cached, output, pair_weight=pair_weight, readout=part)
        write_report(output, report)
        return
    result = compare(partitions, cached, output, pair_weight=pair_weight,
                     readout='mean' if temporal else None, temporal=temporal)
    report = {'complete': True, 'promoted': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
              'public_report_sha256': file_hash(public_report), **result}
    write_report(output, report)


def compare(partitions, cached, output, *, pair_weight, readout=None, temporal=False):
    if readout is not None:
        index = READOUTS.index(readout)
        cached = {text: F.normalize(value.chunk(2)[index], dim=0) for text, value in cached.items()}
    if temporal:
        cached = {
            text: torch.cat((value, value.new_tensor([
                .35 * bool(re.search(pattern, text, re.I)) for pattern in TEMPORAL_CUES.values()
            ])))
            for text, value in cached.items()
        }
    vectors = {text: torch.cat((value, value.new_ones(1))) for text, value in cached.items()}
    tasks = []
    for family in FAMILIES['train']:
        selected = [(vectors[text], intent) for group, text, intent in partitions['train'] if group == family]
        tasks.append((torch.stack([vector for vector, _ in selected]),
                      torch.tensor([intent for _, intent in selected], dtype=torch.float32)))
    weights, updates = {}, {}
    for method in ARMS[1:]:
        weight, updates[method] = train(tasks, tasks[0][0].shape[1], meta=method == 'reptile', seed=1605,
                                        pair_weight=pair_weight)
        prefix = ''.join(f'{part}-' for part in (
            readout, 'paired' if pair_weight else None, 'temporal' if temporal else None
        ) if part)
        path = output.with_name(f'{prefix}{method}.pt')
        torch.save(weight, path)
        weights[method] = {'tensor': weight, 'path': path.name, 'sha256': file_hash(path)}
    report = {'updates': updates, 'train': partitions['train'], 'splits': {},
              'trainable_parameters': tasks[0][0].shape[1],
              'weights': {method: {key: values[key] for key in ('path', 'sha256')} for method, values in weights.items()},
              'scope': 'Binary intent only. Synthetic clauses and public question transfer. Frozen encoder.'}
    if pair_weight:
        report['objective'] = {'binary_cross_entropy': 1., 'paired_ranking': pair_weight, 'target_logit_margin': 1.}
    if temporal:
        report['temporal_cues'] = TEMPORAL_CUES
        report['cue_scale'] = .35
        report['readout'] = readout
        report['scope'] = 'Readout features plus temporal cues developed after reviewing earlier experiments.'
    for split in ('calibration', 'held', 'public'):
        cases = []
        for family, question, intent in partitions[split]:
            labels = {'rules': asks_execution_status(question)}
            margins = {method: float(vectors[question] @ weights[method]['tensor']) for method in ARMS[1:]}
            labels.update((method, value > 0) for method, value in margins.items())
            cases.append({'family': family, 'question': question, 'actual_execution': intent,
                          'predictions': labels, 'logits': margins})
        metrics = {}
        for method in ARMS:
            metrics[method] = {
                'correct': sum(row['predictions'][method] == row['actual_execution'] for row in cases),
                'missed_execution': sum(row['actual_execution'] and not row['predictions'][method] for row in cases),
                'false_execution': sum(not row['actual_execution'] and row['predictions'][method] for row in cases),
            }
        report['splits'][split] = {'cases': cases, 'metrics': metrics}
        print(readout or 'combined', split, len(cases), metrics, flush=True)
    return report


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'public_report', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--pair-weight', type=float, default=0.)
    parser.add_argument('--readout', choices=('both',))
    parser.add_argument('--temporal', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

"""Compare matched learning schedules for ET/PPU service equivalence."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import random
import re

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.research_sources import _words
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import CALIBRATION, HELD, evaluate, normalized
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


TRAIN = (
    ('Limpeza de prateleiras sem aplicação de solvente',
     ('Higienização das prateleiras sem uso de solvente', 'Limpar prateleiras sem empregar solvente'),
     ('Limpeza de prateleiras com aplicação de solvente', 'Pintura de prateleiras sem aplicação de solvente')),
    ('Envio de planilhas em XLSX com fórmulas abertas',
     ('Remessa das planilhas em XLSX com fórmulas disponíveis', 'Enviar planilhas no padrão XLSX sem bloquear fórmulas'),
     ('Envio de planilhas em CSV com fórmulas abertas', 'Envio de planilhas em XLSX com fórmulas bloqueadas')),
    ('Conferência de etiquetas de estantes em dois turnos',
     ('Verificação das etiquetas das estantes em dois turnos', 'Conferir etiquetas de estantes nos dois turnos'),
     ('Conferência de etiquetas de estantes em três turnos', 'Substituição de etiquetas de estantes em dois turnos')),
    ('Transporte interno de estojos com proteção térmica',
     ('Movimentação interna dos estojos com proteção térmica', 'Transportar estojos dentro da unidade com proteção térmica'),
     ('Transporte externo de estojos com proteção térmica', 'Transporte interno de estojos sem proteção térmica')),
)
TRAIN_REQUIREMENTS = (
    ('Classificação de livros por data de emissão',
     ('Classificar livros pela data de emissão', 'Ordenação dos livros por data de emissão'),
     ('Classificação de livros por assunto', 'Classificação de livros por data de recebimento')),
    ('Arquivamento de registros por número de série',
     ('Arquivar registros pelo número de série', 'Guardar registros segundo o número de série'),
     ('Arquivamento de registros por código', 'Arquivamento de registros em ordem alfabética')),
)
SUPPORT = (
    ('Fazer a transcrição das atas de reunião', 'Resumo das atas de reunião'),
    ('Examinar as tubulações visualmente sem desmontagem', 'Inspeção visual de tubulações incluindo desmontagem'),
    ('Entregar catálogos no padrão PDF/A com índice pesquisável', 'Entrega de catálogos em DOCX com índice pesquisável'),
)
FORM = re.compile(r'(?<!\w)(?:pdf/a|pdf|xlsx|csv|docx)(?![\w/])', re.I)
NUMBERS = re.compile(r'\b(?:\d+(?:[.,]\d+)?|um|dois|três|quatro|cinco)\b', re.I)
POLARITY = re.compile(r'\b(?:com|sem|incluindo|excluindo|exceto)\b', re.I)
ORDER = re.compile(r'\b(?:por|em|pela|pelo|segundo(?:\s+a|\s+o)?)\s+'
                   r'(data de emissão|data de recebimento|data em que foram emitid[ao]s|assunto|código|'
                   r'número de série|ordem alfabética)\b', re.I)


def labels(families):
    return [[(left, right, target) for target, values in ((True, equivalent), (False, different)) for right in values]
            for left, equivalent, different in families]


def features(left, right, vectors, structured, *, requirements=False):
    a, b = vectors[left], vectors[right]
    left_words, right_words = _words(left), _words(right)
    signals = [len(left_words & right_words) / len(left_words | right_words), float(a @ b)]
    if structured:
        signals.extend(float(pattern.findall(left.casefold()) == pattern.findall(right.casefold()))
                       for pattern in (FORM, NUMBERS, POLARITY))
    if requirements:
        signal = [[('data de emissão' if term.startswith('data em que foram emitid') else term)
                   for term in ORDER.findall(text.casefold())] for text in (left, right)]
        signals.append(float(signal[0] == signal[1]))
    return torch.cat((a * b, (a - b).abs(), torch.tensor(signals)))


def encode(rows, vectors, structured, *, requirements=False):
    return torch.stack([features(left, right, vectors, structured, requirements=requirements)
                        for left, right, _ in rows]), torch.tensor(
        [float(label) for _, _, label in rows])


def update(model, batch, rate):
    data, expected = batch
    loss = F.binary_cross_entropy_with_logits(model(data).squeeze(-1), expected)
    gradients = torch.autograd.grad(loss, tuple(model.parameters()))
    with torch.no_grad():
        for weight, gradient in zip(model.parameters(), gradients, strict=True):
            weight.sub_(gradient, alpha=rate)


def train(batches, rounds, seed, *, step=update):
    torch.manual_seed(seed)
    sequential = nn.Linear(batches[0][0].shape[-1], 1)
    reptile = deepcopy(sequential)
    rng = random.Random(seed)
    for _ in range(rounds):
        outcomes = []
        for index in rng.sample(range(len(batches)), 2):
            fast = deepcopy(reptile)
            for _ in range(2):
                step(sequential, batches[index], .3)
                step(fast, batches[index], .3)
            outcomes.append(fast)
        with torch.no_grad():
            for parameter, replicas in zip(reptile.parameters(), zip(*(candidate.parameters() for candidate in outcomes))):
                parameter.lerp_(torch.stack(replicas).mean(0), .5)
    return {'sequential': sequential, 'reptile': reptile}


@torch.no_grad()
def probabilities(model, batch):
    return model(batch[0]).squeeze(-1).sigmoid().tolist()


def measure(model, rows, batch, threshold):
    scores = probabilities(model, batch)
    outcomes = [{'et': left, 'ppu': right, 'equivalent': expected, 'accepted': score > threshold, 'score': score}
                for (left, right, expected), score in zip(rows, scores, strict=True)]
    return {**evaluate(outcomes, [row['accepted'] for row in outcomes]), 'rows': outcomes}


def run(profile, output):
    settings = read(profile)
    folds = {name: labels(families) for name, families in (('train', TRAIN), ('calibration', CALIBRATION), ('held', HELD))}
    folds['support'] = [[(family[0], positive, True), (family[0], negative, False)]
                        for family, (positive, negative) in zip(HELD, SUPPORT, strict=True)]
    seen = {name: {(normalized(left), normalized(right)) for family in families for left, right, _ in family}
            for name, families in folds.items()}
    if any(values & other for i, values in enumerate(seen.values()) for other in list(seen.values())[i + 1:]):
        raise ValueError('Evaluation examples overlap')
    texts = sorted({value for families in folds.values() for family in families for left, right, _ in family for value in (left, right)})
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in texts}
    output.mkdir(parents=True, exist_ok=True)
    report = {'complete': False, 'checkpoint_sha256': settings['checkpoint_sha256'], 'arms': {}, 'promoted': False,
              'training_updates_per_arm': 240, 'adaptation_examples_per_family': 2, 'adaptation_updates': 1,
              'training_cases': sum(map(len, folds['train'])), 'partitions': folds,
              'selection': 'Zero false equivalences on calibration; report reserved errors independently.'}
    for structured in (False, True):
        batches = {name: [encode(family, vectors, structured) for family in families] for name, families in folds.items()}
        calibration = [row for family in folds['calibration'] for row in family]
        calibration_batch = encode(calibration, vectors, structured)
        for rule, before in train(batches['train'], rounds=60, seed=821).items():
            name = f'{"structured" if structured else "shared"}_{rule}'
            threshold = max(score for (_, _, label), score in zip(calibration, probabilities(before, calibration_batch)) if not label)
            known_before = measure(before, calibration, calibration_batch, threshold)
            observations = []
            for held_rows, held_batch, support_batch in zip(folds['held'], batches['held'], batches['support'], strict=True):
                candidate = deepcopy(before)
                update(candidate, support_batch, .2)
                observations.append({'before': measure(before, held_rows, held_batch, threshold),
                                     'after': measure(candidate, held_rows, held_batch, threshold),
                                     'known_after': measure(candidate, calibration, calibration_batch, threshold)})
            totals = {phase: {metric: sum(row[phase][metric] for row in observations)
                              for metric in ('equivalents', 'accepted_equivalents', 'scope_changes', 'false_equivalences')}
                      for phase in ('before', 'after')}
            weights = output / (name + '.pt')
            torch.save({'state': before.state_dict(), 'structured': structured, 'threshold': threshold,
                        'checkpoint_sha256': settings['checkpoint_sha256']}, weights)
            report['arms'][name] = {'threshold': threshold, 'known_before': known_before, 'held': observations,
                                    'totals': totals, 'weights_sha256': file_hash(weights)}
            print(name, totals, flush=True)
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

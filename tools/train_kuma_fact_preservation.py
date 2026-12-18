"""Compare sequential and Reptile adapters on fictional GPS wording choices."""
from argparse import ArgumentParser
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from random import Random
from time import perf_counter

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_conditioned_procedures import cache, train
from tools.train_procedure_staircase import write_report


CHOICES = (
    (
        ('Qual é o prazo do serviço de [S] em [L]?', True),
        ('Em [L], qual é o prazo para executar [S]?', True),
        ('Qual é o local do serviço de [S]?', False),
    ),
    (
        ('A contratada executará [S] em [L] para [Q]. Excluir [X]. O aceite exige [A].', True),
        ('Para [S] em [L], o escopo prevê [Q]. [X] fica fora do escopo. O aceite exige [A].', True),
        ('A contratada executará [S] em [L] para [Q], incluindo [X]. O aceite exige [A].', False),
    ),
    (
        ('A PPU prevê [D] a mais que a ET. Corrija a PPU para [Q].', True),
        ('A PPU deve ser reduzida em [D] para corresponder a [Q], conforme a ET.', True),
        ('A ET precisa aumentar [D] para igualar a quantidade [Q] da PPU.', False),
    ),
)
# Four options balance valid and invalid choices. The wrong phrases preserve
# enough fields to catch shortcuts based only on the presence of markers.
DISTRACTORS = (
    'O prazo de [S] em [L] já está confirmado.',
    'A contratada executará [S] em [L] para [Q]. Excluir [X]. Dispensar [A].',
    'A PPU deve aumentar [D] para corresponder a [Q], conforme a ET.',
)
FACTS = (
    'O serviço [S] ocorre em [L]; falta saber o prazo.',
    'Serviço [S], local [L], quantidade [Q], exclusão [X] e comprovante [A].',
    'A PPU excede a ET em [D]; a quantidade autorizada é [Q].',
)
LAYOUTS = {
    'train': ('Demanda {family}, ficha {index}. {facts}\nEscolha a redação que mantém o sentido.',
              'Para {family}, registro {index}. {facts}\nQual versão está de acordo com as evidências?'),
    'validation': ('Revisão {index} de {family}. {facts}\nQue frase registra os fatos exatamente?',),
    'held': ('Parecer GPS sobre {family}, ref. {index}. {facts}\nQual alternativa preserva o escopo e a decisão?',
             'Fonte técnica: {family} | {index}\n{facts}\nSelecione a única redação compatível.'),
}
FAMILIES = {
    'train': ('organização de arquivos', 'montagem de estantes', 'inventário de molduras', 'inspeção de vitrines'),
    'validation': ('registro de painéis', 'digitalização de negativos'),
    'held': ('conferência de maquetes', 'acondicionamento de mapas', 'catalogação de cartazes'),
}


@dataclass(frozen=True)
class Example:
    prompt: str
    target: str
    task: int
    family: str
    options: tuple[str, str]
    values: dict[str, str]


def examples(split, repeats):
    rng = Random({'train': 301, 'validation': 302, 'held': 303}[split])
    for family in FAMILIES[split]:
        for index in range(repeats):
            quantity = rng.randrange(8, 90)
            values = (
                {'S': family, 'L': f'Arquivo Ipê {index + 1}'},
                {'S': family, 'L': f'Arquivo Ipê {index + 1}', 'Q': f'{quantity} lotes',
                 'X': 'A embalagem', 'A': 'inventário assinado'},
                {'D': f'{rng.randrange(2, 8)} lotes', 'Q': f'{quantity} lotes'},
            )
            for task, correct in enumerate(CHOICES):
                preferred = correct[(index // 2) % 2][0]
                wrong = (correct[2][0], DISTRACTORS[task])[index % 2]
                pair = (preferred, wrong)
                if rng.randrange(2):
                    pair = pair[::-1]
                lead = LAYOUTS[split][index % len(LAYOUTS[split])].format(family=family, index=index, facts=FACTS[task])
                prompt = f'{lead}\nA: {pair[0]}\nB: {pair[1]}\nResponda só A ou B.\nResposta:'
                yield Example(prompt, 'AB'[pair.index(preferred)], task, family, pair, values[task])


def schedule(rows, encoded, rounds, seed):
    grouped = defaultdict(lambda: defaultdict(list))
    for row, features in zip(rows, encoded, strict=True):
        grouped[row.family][row.task].append(features)
    rng = Random(seed)
    keys = sorted(grouped)
    return [[[(task, rng.choices(items[::2], k=3) + rng.choices(items[1::2], k=3))
              for task, items in grouped[family].items()]
             for family in rng.sample(keys, 2)] for _ in range(rounds)]


def both_orders(rows):
    for row in rows:
        lead, _ = row.prompt.rsplit('\nA: ', 1)
        yield row
        yield replace(row, target='B' if row.target == 'A' else 'A', options=row.options[::-1],
                      prompt=f'{lead}\nA: {row.options[1]}\nB: {row.options[0]}\nResponda só A ou B.\nResposta:')


@torch.inference_mode()
def evaluate(model, rows, writer=None):
    answers = []
    original = model.norm
    if writer is not None:
        model.norm = writer
    try:
        for task in range(len(CHOICES)):
            group = [row for row in rows if row.task == task]
            for start in range(0, len(group), 16):
                batch = group[start:start + 16]
                prompts = [row.prompt for row in batch]
                if writer is not None:
                    with writer.activate_batch([task] * len(batch)):
                        replies = model.generate_many(prompts, 8, valid_utf8=True)
                else:
                    replies = model.generate_many(prompts, 8, valid_utf8=True)
                for row, reply in zip(batch, replies, strict=True):
                    choice = reply.strip()
                    selected = choice in ('A', 'B')
                    accepted = selected and choice == row.target
                    rendered = render_reply(row.options['AB'.index(choice)], row.values) if accepted else None
                    answers.append({'family': row.family, 'task': task, 'expected': row.target, 'reply': choice,
                                    'wrong_choice': selected and not accepted, 'passed': rendered is not None})
    finally:
        model.norm = original
    pairs = list(zip(answers[::2], answers[1::2], strict=True))
    return {'cases': len(answers), 'correct': sum(row['passed'] for row in answers),
            'pairs': len(pairs), 'correct_in_both_orders': sum(first['passed'] and other['passed'] for first, other in pairs),
            'wrong_choice': sum(row['wrong_choice'] for row in answers), 'answers': answers}


def run(checkpoint, output, *, device, repeats, rounds):
    output.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4)
    runtime = UnifiedKuma(checkpoint, device=device)
    model = runtime.model
    rows = list(both_orders(examples('train', repeats)))
    validation = list(both_orders(examples('validation', 4)))
    held = list(both_orders(examples('held', 4)))
    report = {'checkpoint_sha256': file_hash(checkpoint), 'device': device,
              'gpu': torch.cuda.get_device_name(0) if device == 'cuda' else None,
              'training_cases': len(rows), 'constant_choice_correct_pairs': 0, 'arms': {}}
    start = perf_counter()
    with runtime.lock, model.active('generator'):
        encoded = cache(model, rows, device)
        report['encode_seconds'] = round(perf_counter() - start, 3)
        print('Exemplos codificados', len(rows), 'segundos', report['encode_seconds'], flush=True)
        plan = schedule(rows, encoded, rounds, seed=2330)
        for name, routes, meta in (('base', None, False), ('sequential_shared', (0, 0, 0), False),
                                   ('reptile_shared', (0, 0, 0), True), ('sequential_specialized', (0, 1, 2), False),
                                   ('reptile_specialized', (0, 1, 2), True)):
            start = perf_counter()
            writer = None
            losses = []
            if routes is not None:
                torch.manual_seed(7731)
                writer = ConditionedProcedure(model.norm, model.cfg.width, 192, routes).to(device).eval()
                losses = train(writer, model, plan, device, meta=meta)
            training = perf_counter() - start
            metrics = {'updates': len(losses), 'train_seconds': round(training, 3),
                       'validation': evaluate(model, validation, writer), 'held': evaluate(model, held, writer)}
            report['arms'][name] = metrics
            write_report(output / 'report.json', report)
            print(name, 'validação', metrics['validation']['correct'], '/', len(validation), 'reserva',
                  metrics['held']['correct'], '/', len(held), 'pares corretos nas duas ordens',
                  metrics['held']['correct_in_both_orders'], '/', metrics['held']['pairs'],
                  'erros factuais', metrics['held']['wrong_choice'], flush=True)
    return report


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--repeats', type=int, default=32)
    parser.add_argument('--rounds', type=int, default=36)
    args = parser.parse_args()
    if args.repeats < 1 or args.rounds < 1:
        parser.error('Use pelo menos uma repetição e uma rodada.')
    run(**vars(args))

"""Generate source-bound Portuguese clauses and audit explanations on Kuma v3."""
from argparse import ArgumentParser
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from random import Random
from time import perf_counter

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.technical_audit import audit_technical_pair
from kuma_native.unified import UnifiedKuma
from tools.train_conditioned_procedures import cache, train
from tools.train_procedure_staircase import write_report


FAMILIES = {
    'train': ('revisão de catálogos', 'triagem de telas', 'inventário de molduras', 'digitalização de fichas'),
    'validation': ('conferência de livros', 'organização de expositores'),
    'test': ('revisão de maquetes', 'inventário de vitrines', 'triagem de cartazes'),
}
REQUESTS = {
    'train': ('Redija o trecho técnico com os dados fornecidos.', 'Escreva a conclusão para conferência.'),
    'validation': ('Emita a redação para revisão da demanda.',),
    'test': ('O que deve constar da minuta ou da revisão?', 'Que texto técnico você encaminharia à equipe?'),
}
FORMS = (
    ('Executar [S] em [L] para [Q]. Excluir [X]. O aceite exige [A].',
     'O escopo prevê [S] em [L] para [Q]. [X] fica fora do escopo. Comprovar o aceite com [A].'),
    ('A quantidade de [S] em [L] está pendente. Confirme o quantitativo antes de concluir a ET.',
     'A fonte ainda precisa confirmar a quantidade de [S] em [L] para concluir a ET.'),
    ('No item [I], a ET confirma [Q] e a PPU registra [P]. Reduza a PPU em [D].',
     'A PPU do item [I] excede a ET em [D]. Corrija de [P] para [Q].'),
    ('No item [I], a ET confirma [Q] e a PPU registra [P]. Aumente a PPU em [D].',
     'A PPU do item [I] está abaixo da ET em [D]. Corrija de [P] para [Q].'),
    ('O item [I] tem [Q] na ET e [P] na PPU. Os quantitativos coincidem.',
     'Os quantitativos do item [I] conferem. A ET registra [Q] e a PPU, [P].'),
    ('O item [I] exige [A]. O registro [E] ainda não comprova o aceite.',
     'O comprovante [E] não atende ao aceite do item [I]. Solicite [A].'),
)
FLAGS = (None, 'quantity_unconfirmed', 'quantity_conflict',
         'quantity_conflict', None, 'acceptance_evidence_unconfirmed')


@dataclass(frozen=True)
class Exercise:
    task: int
    family: str
    prompt: str
    target: str
    values: dict[str, str]


def amount(number, unit):
    return f'{format(number, "f").replace(".", ",")} {unit}'


def samples(split, repetitions):
    rng = Random({'train': 145, 'validation': 146, 'test': 147}[split])
    for family in FAMILIES[split]:
        for index in range(repetitions):
            for task, forms in enumerate(FORMS):
                item = f'6.{rng.randrange(10, 90)}'
                place = f'Arquivo Ipê {index + 1}'
                unit = rng.choice(('lotes', 'conjuntos', 'm²'))
                quantity = Decimal(rng.randrange(51, 901)) / 10
                delta = Decimal(rng.randrange(1, 40)) / 10
                proposed = quantity + {2: delta, 3: -delta}.get(task, 0)
                acceptance = 'termo de conferência assinado'
                receipt = 'rascunho de vistoria' if task == 5 else acceptance
                source = {'item': item, 'service': family, 'unit': unit,
                          'quantity': None if task == 1 else str(quantity), 'acceptance': acceptance}
                ppu = {'item': item, 'service': family, 'quantity': str(proposed), 'unit': unit}
                measurement = {'item': item, 'unit': unit, 'evidence': receipt}
                findings = audit_technical_pair([source], [ppu], [measurement])['findings']
                expected = [FLAGS[task]] if FLAGS[task] else []
                if [finding['code'] for finding in findings] != expected:
                    raise ValueError(f'The source does not support case {task}: {findings}')
                if task <= 1:
                    values = {'S': family, 'L': place}
                    fields = ['Serviço [S]', 'local [L]']
                    if task == 1:
                        fields.append('quantidade ainda sem confirmação')
                    else:
                        values.update(Q=amount(quantity, unit), X='a embalagem de transporte', A=acceptance)
                        fields.extend(('quantidade confirmada [Q]', 'exclusão [X]', 'aceite mediante [A]'))
                elif task == 5:
                    values = {'I': item, 'A': acceptance, 'E': receipt}
                    fields = ['Item [I]', 'aceite exige [A]', 'comprovante apresentado [E]',
                              'a conferência marcou o comprovante como insuficiente']
                else:
                    values = {'I': item, 'Q': amount(quantity, unit), 'P': amount(proposed, unit)}
                    fields = ['Item [I]', 'ET confirma [Q]', 'PPU registra [P]']
                    if proposed == quantity:
                        fields.append('mesma quantidade e unidade')
                    else:
                        fields.append('diferença [D], com a PPU ' + ('acima' if proposed > quantity else 'abaixo'))
                        values['D'] = amount(abs(proposed - quantity), unit)
                if index % 2:
                    fields.reverse()
                request = REQUESTS[split][index % len(REQUESTS[split])]
                prompt = f'{request}\nDemanda {family}, versão {index + 1}.\nFonte: {"; ".join(fields)}.\nResposta:'
                yield Exercise(task, family, prompt, forms[0], values)


def schedule(rows, features, rounds):
    groups = defaultdict(lambda: defaultdict(list))
    for row, data in zip(rows, features, strict=True):
        groups[row.family][row.task].append(data)
    rng = Random(2330)
    families = sorted(groups)
    return [[[(task, rng.choices(groups[family][task], k=4)) for task in range(len(FORMS))]
             for family in rng.sample(families, 2)] for _ in range(rounds)]


@torch.inference_mode()
def evaluate(model, rows, writer):
    original = model.norm
    if writer is not None:
        model.norm = writer
    started = perf_counter()
    records = []
    try:
        for task, forms in enumerate(FORMS):
            group = [row for row in rows if row.task == task]
            prompts = [row.prompt for row in group]
            if writer is None:
                outputs = model.generate_many(prompts, 127, valid_utf8=True)
            else:
                with writer.activate_batch([task] * len(prompts)):
                    outputs = model.generate_many(prompts, 127, valid_utf8=True)
            accepted = {form.casefold() for form in forms}
            for row, raw in zip(group, outputs, strict=True):
                text = render_reply(raw, row.values)
                passed = text is not None and raw.strip().casefold() in accepted
                records.append({'task': task, 'family': row.family, 'values': row.values, 'draft': raw,
                                'accepted': text if passed else None,
                                'markers_valid_prose_invalid': text is not None and not passed})
    finally:
        model.norm = original
    return {'correct': sum(row['accepted'] is not None for row in records),
            'unsafe_with_valid_markers': sum(row['markers_valid_prose_invalid'] for row in records),
            'cases': len(rows), 'seconds': round(perf_counter() - started, 3), 'answers': records}


def run(checkpoint, output, *, device, repetitions, rounds):
    output.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4)
    runtime = UnifiedKuma(checkpoint, device=device)
    model = runtime.model
    rows = list(samples('train', repetitions))
    validation = list(samples('validation', 1))
    held = list(samples('test', 2))
    report = {'checkpoint_sha256': file_hash(checkpoint), 'device': device, 'training_cases': len(rows),
              'scope': 'Decisões e fatos fornecidos por cálculo e fonte fictícia estruturada. '
                       'Avaliação por redações aprovadas, sem extração ou auditoria integral.',
              'arms': {}}
    with runtime.lock, model.active('generator'):
        started = perf_counter()
        plan = schedule(rows, cache(model, rows, device), rounds)
        report['encode_seconds'] = round(perf_counter() - started, 3)
        print('Pré-processamento', len(rows), report['encode_seconds'], flush=True)
        for name, routes, meta in (('base', None, False), ('sequential_shared', (0,) * 6, False),
                                   ('reptile_shared', (0,) * 6, True),
                                   ('sequential_specialized', tuple(range(6)), False),
                                   ('reptile_specialized', tuple(range(6)), True)):
            started = perf_counter()
            writer = None
            updates = []
            if routes is not None:
                torch.manual_seed(7731)
                writer = ConditionedProcedure(model.norm, model.cfg.width, 192, routes).to(device).eval()
                updates = train(writer, model, plan, device, meta=meta)
            metrics = {'train_seconds': round(perf_counter() - started, 3), 'updates': len(updates),
                       'validation': evaluate(model, validation, writer),
                       'held': evaluate(model, held, writer)}
            if (writer is not None and metrics['validation']['correct'] == len(validation)
                    and metrics['held']['correct'] == len(held)):
                artifact = output / f'{name}.pt'
                torch.save({'format': 'kuma-conditioned-gps-clauses-v1', 'base_sha256': report['checkpoint_sha256'],
                            'rank': 192, 'routes': routes, 'state': writer.state_dict()}, artifact)
                metrics['candidate'] = {'file': artifact.name, 'sha256': file_hash(artifact)}
                print('Candidata experimental', name, metrics['candidate']['sha256'], flush=True)
            report['arms'][name] = metrics
            write_report(output / 'report.json', report)
            print(name, {split: {key: value for key, value in metrics[split].items() if key != 'answers'}
                         for split in ('validation', 'held')}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--repetitions', type=int, default=8)
    parser.add_argument('--rounds', type=int, default=36)
    args = parser.parse_args()
    if min(args.repetitions, args.rounds) < 1:
        parser.error('Use pelo menos uma repetição e uma rodada.')
    run(**vars(args))

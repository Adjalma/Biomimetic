"""Train a residual writer for precomputed GPS findings with protected fact slots."""
from argparse import ArgumentParser
from dataclasses import dataclass
import json
from pathlib import Path
from time import perf_counter

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.unified import UnifiedKuma
from tools.train_conditioned_procedures import cache, train


WORDING = (
    'A ET prevê [E]. A PPU indica [P]. A diferença é de [D].',
    'A ET registra [E]. A PPU usa [P]. Confira a unidade.',
    'A ET prevê [E]. A PPU precisa de confirmação do quantitativo.',
)
KEYS = ('EPD', 'EP', 'E')
KINDS = ('divergência de quantidade', 'divergência de unidade', 'quantidade pendente')


@dataclass(frozen=True)
class Sample:
    prompt: str
    target: str


def prompt(kind, family, layout):
    markers = ', '.join(f'[{key}]' for key in KEYS[kind])
    if layout == 2:
        return f'Parecer de {family}. Achado confirmado: {KINDS[kind]}.\nEvidências: {markers}. Explique o achado.\nResposta:'
    instruction = ('Explique a medida para revisar a planilha.', 'Redija uma nota técnica breve com os campos informados.')[layout]
    return f'Auditoria de {family}.\nClassificação calculada: {KINDS[kind]}.\nDados: {markers}.\n{instruction}\nResposta:'


def run(profile, output):
    output.mkdir(parents=True, exist_ok=True)
    settings = json.loads(profile.read_bytes())
    torch.set_num_threads(2)
    runtime = UnifiedKuma.from_profile(profile, settings)
    model = runtime.model
    normal = model.norm
    train_families = ('ensaios', 'limpeza', 'treinamento', 'montagem')
    reserve_families = ('dutos', 'guindastes', 'sondagem', 'almoxarifado')
    samples = [[Sample(prompt(kind, family, layout), WORDING[kind])
                for layout in range(2)] for kind in range(3) for family in train_families]
    reserved = [(kind, family, prompt(kind, family, 2)) for kind in range(3) for family in reserve_families]
    started = perf_counter()
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'training_cases': 24,
              'held_out_cases': len(reserved), 'promoted': False, 'methods': {}}
    with runtime.lock, model.active('writer'):
        encoded = [cache(model, group, 'cpu') for group in samples]
        grouped = [[(index // len(train_families), group[:1]), (index // len(train_families), group[1:])]
                   for index, group in enumerate(encoded)]
        episodes = [grouped for _ in range(8)]
        for method in ('base', 'sequential', 'reptile'):
            phase = perf_counter()
            writer = None
            if method != 'base':
                torch.manual_seed(247)
                writer = ConditionedProcedure(normal, model.cfg.width, 48, (0, 1, 2)).eval()
                history = train(writer, model, episodes, 'cpu', meta=method == 'reptile')
                torch.save({'weights': writer.state_dict(), 'checkpoint_sha256': settings['checkpoint_sha256']},
                           output / f'{method}-experimental.pt')
            train_s = perf_counter() - phase
            phase = perf_counter()
            rows = []
            model.norm = writer or normal
            try:
                for kind in range(3):
                    group = [(family, text) for case, family, text in reserved if case == kind]
                    inputs = [text for _, text in group]
                    if writer is None:
                        results = model.generate_many(inputs, 78, valid_utf8=True)
                    else:
                        with writer.activate(kind):
                            results = model.generate_many(inputs, 78, valid_utf8=True)
                    facts = {key: {'E': '24 unidades', 'P': '26 unidades' if kind == 0 else '24 lotes',
                                   'D': '2 unidades'}[key] for key in KEYS[kind]}
                    for (family, _), raw in zip(group, results, strict=True):
                        exact = raw.strip() == WORDING[kind]
                        rows.append({'kind': KINDS[kind], 'family': family, 'raw': raw, 'exact': exact,
                                     'rendered': render_reply(raw, facts) if exact else None})
            finally:
                model.norm = normal
            report['methods'][method] = {'correct': sum(row['exact'] for row in rows), 'rows': rows,
                                         'training_seconds': round(train_s, 3),
                                         'inference_seconds': round(perf_counter()-phase, 3),
                                         'updates': len(history) if writer is not None else 0}
            print(method, report['methods'][method]['correct'], '/', len(reserved), flush=True)
    report['elapsed_seconds'] = round(perf_counter()-started, 3)
    (output/'resultado.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    run(**vars(parser.parse_args()))

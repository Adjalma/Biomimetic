"""Train isolated 500M adapters for evidence-based technical audit decisions."""

from argparse import ArgumentParser
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
import json

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.unified import UnifiedKuma
from kuma_native.verified_quantities import compare_quantities
from tools.train_conditioned_procedures import cache, train


LABELS = ('COERENTE', 'DIVERGENTE', 'PENDENTE')


@dataclass(frozen=True)
class Case:
    prompt: str
    target: str


def cases(family, index, *, reserved=False, fact_checked=False):
    quantity = 11 + index * 3
    wrong = quantity + 2
    if fact_checked:
        prefix = ('Registro de medição de' if reserved else 'Conferência técnica de') + f' {family}.'
        checks = {'equal': 'CONFERE', 'different': 'DIVERGE', 'proposal_unconfirmed': 'FALTA'}
        return [Case(f'{prefix}\nResultado da verificação quantitativa: {checks[compare_quantities(quantity, actual)[0]]}.\n'
                     'Classifique a conclusão da auditoria.\nResposta:', label)
                for actual, label in zip((quantity, wrong, None), LABELS, strict=True)]
    if reserved:
        return [Case(f'Revisão de {family}. Regra: o total precisa coincidir nas duas fontes.\n'
                     f'Planilha registra {actual} unidades. A ordem vigente determina {quantity} unidades.\n'
                     'Situação técnica:', label)
                for actual, label in zip((str(quantity), str(wrong), 'valor ainda não informado'), LABELS, strict=True)]
    return [Case(f'Auditoria de {family}. Compare os quantitativos.\nET: {quantity} unidades. '
                 f'PPU: {actual}.\nConclusão:', label)
            for actual, label in zip((f'{quantity} unidades', f'{wrong} unidades', 'quantidade a confirmar'), LABELS, strict=True)]


def run(profile: Path, output: Path, fact_checked=False):
    output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(2)
    settings = json.loads(profile.read_bytes())
    runtime = UnifiedKuma.from_profile(profile, settings)
    model = runtime.model
    base_norm = model.norm
    train_groups = [cases(family, i, fact_checked=fact_checked) for i, family in enumerate(('bombas', 'filtros', 'treinamentos', 'portas',
                                                               'sinalização', 'válvulas', 'amostras', 'dutos'))]
    held = [case for i, family in enumerate(('sensores', 'andaimes', 'cabos', 'relatórios'), 20)
            for case in cases(family, i, reserved=True, fact_checked=fact_checked)]
    prompts = [case.prompt for case in held]

    def evaluate(writer=None):
        model.norm = writer or base_norm
        try:
            if writer is None:
                raw = model.generate_many(prompts, 26, valid_utf8=True)
            else:
                with writer.activate(0):
                    raw = model.generate_many(prompts, 26, valid_utf8=True)
        finally:
            model.norm = base_norm
        return [{'expected': case.target, 'response': text.strip(), 'correct': text.strip() == case.target}
                for case, text in zip(held, raw, strict=True)]

    started = perf_counter()
    with runtime.lock, model.active('generator'):
        encoded = [cache(model, group, 'cpu') for group in train_groups]
        batches = [[(0, [feature]) for feature in group] for group in encoded]
        schedule = [batches for _ in range(6)]
        report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'train_count': 24, 'fact_checked': fact_checked,
                  'reserved_count': len(held), 'training_seconds': {}, 'baseline': evaluate(), 'methods': {},
                  'promoted': False}
        for method in ('sequential', 'reptile'):
            torch.manual_seed(241)
            writer = ConditionedProcedure(base_norm, model.cfg.width, 32, (0,)).eval()
            phase = perf_counter()
            losses = train(writer, model, schedule, 'cpu', meta=method == 'reptile')
            report['training_seconds'][method] = round(perf_counter()-phase, 3)
            outcomes = evaluate(writer)
            report['methods'][method] = {'updates': len(losses), 'cases': outcomes,
                                        'correct': sum(row['correct'] for row in outcomes)}
            torch.save(writer.state_dict(), output/f'{method}-experimental.pt')
            print(method, report['methods'][method]['correct'], '/', len(held), flush=True)
    report['elapsed_seconds'] = round(perf_counter()-started, 3)
    (output/'resultado.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--fact-checked', action='store_true')
    run(**vars(parser.parse_args()))

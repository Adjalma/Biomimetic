"""Compare localized five-opinion writers on frozen Kuma 500M weights."""
from argparse import ArgumentParser
from dataclasses import dataclass
import json
from pathlib import Path
from time import perf_counter

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.gps_opinion_writer import RANK, ROUTES, TOPICS, WORDING, checked_opinion, generate_opinions, opinion_prompt
from kuma_native.unified import UnifiedKuma
from tools.train_conditioned_procedures import cache, train

STATUSES = ('conferido', 'divergência identificada', 'evidência insuficiente')


@dataclass(frozen=True)
class Sample:
    prompt: str
    target: str


def run(profile, output):
    start = perf_counter()
    torch.set_num_threads(2)
    settings = json.loads(profile.read_bytes())
    runtime = UnifiedKuma.from_profile(profile, settings)
    model = runtime.model
    groups = [[Sample(opinion_prompt(route, family, status, i % 2), WORDING[route])
               for i, (family, status) in enumerate(zip(('bombas', 'válvulas', 'filtros', 'portas', 'caldeiras', 'sensores'), STATUSES * 2, strict=True))]
              for route in ROUTES]
    reserved = [(route, family, status) for route in ROUTES
                for family, status in zip(('dutos', 'sondagem', 'andaimes'), STATUSES, strict=True)]
    prompts = [opinion_prompt(route, family, status) for route, family, status in reserved]
    routes = [route for route, _, _ in reserved]
    with runtime.lock, model.active('writer'):
        encoded = [cache(model, group, 'cpu') for group in groups]
        normal = model.norm
    schedule = [[[(route, features[i:i + 3]), (route, features[3-i:6-i])]
                 for route, features in enumerate(encoded)] for i in range(3)] * 24
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'examples': sum(map(len, groups)),
              'reserved': len(reserved), 'experimental': True, 'methods': {}}
    output.mkdir(parents=True, exist_ok=True)
    for method in ('base', 'sequential', 'reptile'):
        phase = perf_counter()
        writer = None
        updates = 0
        if method != 'base':
            torch.manual_seed(863)
            writer = ConditionedProcedure(normal, model.cfg.width, RANK, ROUTES).eval()
            with runtime.lock, model.active('writer'):
                updates = len(train(writer, model, schedule, 'cpu', meta=method == 'reptile'))
            torch.save({'checkpoint_sha256': settings['checkpoint_sha256'], 'weights': writer.state_dict()}, output / f'{method}.pt')
        training_ms = round((perf_counter() - phase) * 1000)
        phase = perf_counter()
        raw = [text for i in range(0, len(prompts), 5)
               for text in generate_opinions(runtime, writer, prompts[i:i + 5], routes[i:i + 5])]
        rows = [{'topic': TOPICS[route], 'family': family, 'status': status, 'raw': text,
                 'correct': checked_opinion(route, text, 'fonte reservada') is not None}
                for (route, family, status), text in zip(reserved, raw, strict=True)]
        report['methods'][method] = {'correct': sum(row['correct'] for row in rows), 'updates': updates,
                                     'training_ms': training_ms, 'test_ms': round((perf_counter() - phase) * 1000), 'rows': rows}
        print(method, report['methods'][method]['correct'], '/', len(reserved), flush=True)
    report['elapsed_ms'] = round((perf_counter() - start) * 1000)
    (output / 'resultado.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    run(**vars(parser.parse_args()))

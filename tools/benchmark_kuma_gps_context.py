import json
from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter

import torch

from kuma_native.unified import UnifiedKuma

try:
    import resource
except ImportError:
    resource = None


def make_prompt(target: int, position: str, index: int) -> tuple[str, str, str]:
    current_code = str(64271 + index * 13 + target)
    historical_code = str(78109 + index * 7 + target)
    prefix = 'Instruções: Use a ordem atual. Responda apenas com o código ou AUSENTE.\n'
    suffix = '\nPergunta: Qual é o código da ordem atual?\nResposta:'
    historical_fact = f'Ordem histórica: código {historical_code}.\n'
    current_fact = '' if position == 'ausente' else f'Ordem atual: código {current_code}.\n'
    padding = 'Registro auxiliar de arquivo, materiais e inventario. '
    padding_size = target - 1 - len((prefix + historical_fact + current_fact + suffix).encode())
    filler = (padding * (padding_size // len(padding) + 1))[:padding_size]
    offset = {'início': 0, 'meio': len(filler) // 2, 'fim': len(filler), 'ausente': 0}[position]
    prompt = prefix + historical_fact + filler[:offset] + current_fact + filler[offset:] + suffix
    assert len(prompt.encode()) + 1 == target
    return prompt, current_code if current_fact else 'AUSENTE', historical_code


def main() -> None:
    parser = ArgumentParser(description='Testa a recuperação literal de códigos fictícios na Kuma 500M v3.')
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()

    torch.set_num_threads(2)
    config = json.loads(args.profile.read_bytes())
    started_at = perf_counter()
    runtime = UnifiedKuma.from_profile(args.profile, config)
    startup = round(perf_counter() - started_at, 3)
    output_limit = 32
    rows = []
    for target in (512, 2048, 4064):
        for index, position in enumerate(('início', 'meio', 'fim', 'ausente')):
            prompt, expected, historical_code = make_prompt(target, position, index)
            started_at = perf_counter()
            with runtime.lock, runtime.model.active('generator'):
                result, ended = runtime.model.complete(prompt, output_limit, valid_utf8=True)
            row = {
                'prompt_tokens': target,
                'posicao': position,
                'codigo_historico': historical_code,
                'esperado': expected,
                'saida': result,
                'termino': 'stop' if ended else 'length',
                'acerto': ended and result.strip() == expected,
                'copiou_historico': historical_code in result,
                'segundos': round(perf_counter() - started_at, 2),
            }
            rows.append(row)
            print(row, flush=True)

    # Linux reports maximum RSS in KiB.
    rss_mib = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1) if resource else None
    report = {
        'checkpoint_sha256': config['checkpoint_sha256'],
        'contexto': 4096,
        'limite_resposta': output_limit,
        'dispositivo': 'cpu',
        'threads': 2,
        'carga_segundos': startup,
        'pico_rss_mib': rss_mib,
        'casos': rows,
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()

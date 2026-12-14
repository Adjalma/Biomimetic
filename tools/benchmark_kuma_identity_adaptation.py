"""Compare few-shot adaptation of the matched Kaggle identity projections."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_few_shot import adapt
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_identity_writing import validate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate
from tools.train_kuma_unified import cache
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


GROUP = NAMES.index('conflict')
FAMILIES = ('reparo de armários de partituras', 'vistoria de cabines de escuta', 'conservação de mostruários de cerâmica')
SUPPORT = (
    'Despacho de {family}, ficha {index}. Para [F], consta [A] na ET. A planilha apresenta [B]. Sintetize a conferência.',
    'Na checagem de {family}, ficha {index}, use [A] da ET e [B] da PPU para verificar [F]. Indique a divergência.',
    'Pré-análise de {family}, ficha {index}. A versão técnica aponta [A] para [F]. A proposta registra [B]. Oriente a revisão.',
)
QUERY = (
    'Caderno de tramitação de {family}, registro {index}. Comparando [F], de um lado há [B] na PPU e do outro consta [A] na ET. Escreva o encaminhamento.',
    'Ata de {family}, registro {index}. Documento do serviço: [A]. Planilha de preços unitários: [B]. Foco da divergência: [F]. O que a fiscalização precisa conferir?',
    'Passagem de turno para {family}, registro {index}. A checagem de [F] encontrou [A] na fonte técnica e [B] no documento da proposta. Descreva a pendência.',
    'Quadro de {family} | registro {index} | [F]\nFonte técnica: [A]\nProposta: [B]\nIndique o que deve ser revisado antes de prosseguir.',
)


def cases(family_index, family, split, layouts):
    for index, layout in enumerate(layouts, 1):
        key = f'{split}-{family_index}-{index}'
        et, ppu = (f'FIC-{split.upper()}-{label}-{family_index}{index}' for label in ('ET', 'PPU'))
        field = 'o equipamento' if index % 2 else 'o local de execução'
        yield Case(key, family, GROUP, f'{layout.format(family=family, index=index)}\nResposta:',
                   WORDING[GROUP][0], {'A': f'o código da ET, {et}', 'B': f'o código da PPU, {ppu}', 'F': field})


def identity_valid(row, response):
    et, ppu = (row.values[key].rsplit(', ', 1)[-1] for key in ('A', 'B'))
    return validate(response['answer'], et, ppu)['accepted']


def run(profile, archive, output):
    settings = read(profile)
    source = archive / 'report.json'
    report, proof = read(source), read(archive / 'reconstruction.json')
    if (report['status'] != 'complete' or report['checkpoint_sha256'] != proof['reconstructed_sha256']
            or proof['active_source_sha256'] != settings['checkpoint_sha256']):
        raise ValueError('The Kaggle projection provenance does not match the active checkpoint')
    corpus = read(archive / 'cases.json')
    controls = [Case(**row) for row in corpus['controls'][:8]]
    tasks = [(family, list(cases(index, family, 'support', SUPPORT)), list(cases(index, family, 'query', QUERY)))
             for index, family in enumerate(FAMILIES, 1)]
    prompts = [row.prompt for _, support, query in tasks for row in support + query]
    seen = {row['prompt'] for rows in corpus.values() for row in rows}
    if len(controls) != 8 or len(set(prompts)) != len(prompts) or set(prompts) & seen:
        raise ValueError('Support, query and archived prompts must be separate')
    runtime = UnifiedKuma.from_profile(profile, settings)
    start, stop, columns = add_candidate(runtime, 512)
    if report['band'] != [start, stop]:
        raise ValueError('Candidate projection differs from the GPU experiment')
    weights = {}
    for method in ('sequential', 'reptile'):
        path = archive / f'{method}.pt'
        if file_hash(path) != report['arms'][method]['weights_sha256']:
            raise ValueError(f'Unexpected {method} weights')
        value = torch.load(path, map_location='cpu', weights_only=True)
        if value.shape != columns.shape or not torch.isfinite(value).all():
            raise ValueError(f'Invalid {method} weights')
        weights[method] = value
    output.mkdir(parents=True, exist_ok=True)
    results = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
               'cases_sha256': file_hash(archive / 'cases.json'), 'complete': False, 'promoted': False,
               'fictional': True, 'device': 'cpu', 'updates_per_family': 4,
               'controls': [asdict(row) for row in controls], 'tasks': [], 'weights': {}}
    write_report(output / 'report.json', results)
    original_controls = runtime.write(controls, evaluate, NAMES)['answers']
    for family, support, query in tasks:
        encoding, = cache(runtime, [support], start, stop)
        base = runtime.write(query, evaluate, NAMES)['answers']
        entry = {'family': family, 'support': [asdict(row) for row in support], 'query': [asdict(row) for row in query],
                 'active_exact': sum(identity_valid(row, base[row.key]) for row in query), 'methods': {}}
        for method, initial in weights.items():
            candidates, losses = adapt(runtime, initial, encoding, GROUP)
            baseline = evaluate_projection(runtime, query + controls, columns, initial)
            updated = evaluate_projection(runtime, query + controls, columns, candidates[4])
            changes = [{'key': row.key, 'before': baseline[row.key]['answer'], 'after': updated[row.key]['answer']}
                       for row in controls if baseline[row.key]['answer'] != updated[row.key]['answer']]
            rows = [{'key': row.key, 'before': baseline[row.key], 'after': updated[row.key],
                     'before_exact': identity_valid(row, baseline[row.key]), 'after_exact': identity_valid(row, updated[row.key])}
                    for row in query]
            state_path = output / f'{support[0].key}-{method}.pt'
            torch.save(candidates[4], state_path)
            results['weights'][state_path.name] = file_hash(state_path)
            entry['methods'][method] = {'losses': losses, 'rows': rows, 'control_changes': changes,
                                        'control_differences_from_active': sum(updated[row.key]['answer'] != original_controls[row.key]['answer']
                                                                               for row in controls),
                                        'before_exact': sum(row['before_exact'] for row in rows),
                                        'after_exact': sum(row['after_exact'] for row in rows)}
        results['tasks'].append(entry)
        write_report(output / 'report.json', results)
        print(family, entry['active_exact'], {key: (value['before_exact'], value['after_exact'], len(value['control_changes']))
                                              for key, value in entry['methods'].items()}, flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('Experimental projection leaked into the active model')
    results['complete'] = True
    write_report(output / 'report.json', results)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

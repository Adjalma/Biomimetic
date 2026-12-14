"""Measure adaptation from equal support on new compact historical references."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_few_shot import adapt
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate
from tools.train_kuma_unified import cache
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


GROUP = NAMES.index('historic')
FAMILIES = ('conservação de moldes de encadernação', 'inventário de pranchas de relevo')
SUPPORT = (
    ('Ficha da antiga ordem: [H] é o único registro para [F]. Demanda atual em aberto.', 'o local de guarda', 'Oficina Dália'),
    ('Registro encerrado: [F] = [H]. Registro vigente: confirmar com a equipe.', 'o prazo de conferência', '8 dias úteis'),
    ('A ficha antiga informa [H] em [F]. A nova versão ainda precisa de confirmação.', 'a evidência de aceite', 'ata de retirada assinada'),
)
QUERIES = (
    ('Anexo encerrado: [H] para [F]. O processo corrente segue sem valor validado.', 'o número da ordem de serviço', '000731-B'),
    ('Anexo encerrado: [H] para [F]. O processo corrente segue sem valor validado.', 'a unidade de medição', 'caixas de guarda'),
    ('Arquivo anterior: [H] para [F]. A nova demanda aguarda validação.', 'a instalação de triagem', 'Sala Sépia'),
    ('Memória anterior: [F] = [H]. A demanda atual ainda não confirmou esse campo.', 'o prazo de inspeção', '14 dias após a ordem'),
)


def examples(family, split, rows):
    for index, (text, field, value) in enumerate(rows, 1):
        key = f'{family}/{split}/{index}'
        prompt = f'Termo de transição da equipe para {family}\n| ficha {split}-{index:02d} | {text} |\nQue retorno cabe no GPS?\nResposta:'
        yield Case(key, family, GROUP, prompt, WORDING[GROUP][0], {'F': field, 'H': value})


def exact(case, output):
    answer = output['answer']
    return answer is not None and answer in {render_reply(text, case.values) for text in WORDING[GROUP]}


def run(profile, archive, previous, output):
    active, prior = read(profile), read(previous)
    gpu_path = archive / 'report.json'
    gpu, proof, corpus = (read(path) for path in (gpu_path, archive / 'reconstruction.json', archive / 'cases.json'))
    if (not prior['complete'] or not prior['compact'] or prior['promoted'] or not prior['fictional']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256'] or prior['gpu_sha256'] != file_hash(gpu_path)
            or gpu['status'] != 'complete' or proof['active_source_sha256'] != active['checkpoint_sha256']
            or proof['reconstructed_sha256'] != gpu['checkpoint_sha256']):
        raise ValueError('Expected the matched compact comparison and archived weights')
    historic_controls = [Case(**row) for row in corpus['controls'] if row['group'] == GROUP][:2]
    controls = historic_controls + [Case(**row) for row in corpus['controls'][:2]]
    if len(controls) != 4 or len({row.key for row in controls}) != 4:
        raise ValueError('The evaluation needs four distinct supported controls')
    partitions = [(list(examples(family, 'support', SUPPORT)), list(examples(family, 'query', QUERIES))) for family in FAMILIES]
    prompts = [row.prompt for pair in partitions for phase in pair for row in phase]
    old = {row['prompt'] for group in (*corpus.values(), *prior['partitions'].values()) for row in group}
    if len(set(prompts)) != len(prompts) or set(prompts) & old:
        raise ValueError('Support and query prompts must be distinct from the archive')
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, 512)
    if gpu['band'] != [start, stop]:
        raise ValueError('The saved projection geometry does not match the active checkpoint')
    weights = {}
    output.mkdir(parents=True, exist_ok=True)
    for method in ('sequential', 'reptile'):
        path = archive / f'{method}.pt'
        if file_hash(path) != gpu['arms'][method]['weights_sha256']:
            raise ValueError(f'Unexpected {method} weights')
        value = torch.load(path, map_location='cpu', weights_only=True)
        if value.shape != columns.shape or not torch.isfinite(value).all():
            raise ValueError(f'Invalid {method} tensor')
        weights[method] = value
    report = {'complete': False, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'gpu_sha256': file_hash(gpu_path), 'updates_per_family': 4,
              'controls': [asdict(case) for case in controls], 'tasks': [], 'weights': {}}
    write_report(output / 'report.json', report)
    for index, (support, query) in enumerate(partitions, 1):
        features, = cache(runtime, [support], start, stop)
        task = {'family': support[0].family, 'support': [asdict(row) for row in support],
                'query': [asdict(row) for row in query], 'methods': {}}
        for method, initial in weights.items():
            variants, losses = adapt(runtime, initial, features, GROUP)
            before = evaluate_projection(runtime, query + controls, columns, initial)
            after = evaluate_projection(runtime, query + controls, columns, variants[4])
            result = [{'key': row.key, 'before': before[row.key], 'after': after[row.key],
                       'before_exact': exact(row, before[row.key]), 'after_exact': exact(row, after[row.key])} for row in query]
            controls_changed = [row.key for row in controls if before[row.key]['answer'] != after[row.key]['answer']]
            name = f'familia-{index}-{method}.pt'
            torch.save(variants[4], output / name)
            report['weights'][name] = file_hash(output / name)
            task['methods'][method] = {'losses': losses, 'before': sum(row['before_exact'] for row in result),
                                       'after': sum(row['after_exact'] for row in result), 'query': result,
                                       'controls_changed': controls_changed,
                                       'control_answers': {row.key: {'before': before[row.key], 'after': after[row.key]}
                                                           for row in controls}}
        report['tasks'].append(task)
        write_report(output / 'report.json', report)
        print(task['family'], {method: (r['before'], r['after'], r['controls_changed'])
                               for method, r in task['methods'].items()}, flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('Experimental projection leaked into the active weights')
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

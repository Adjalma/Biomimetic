"""Compare sequential and Reptile updates in two widths on fictional GPS cases."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import GROUP, exact
from tools.benchmark_kuma_few_shot import adapt
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate, normalize_historical_case
from tools.train_kuma_unified import cache, train
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = {
    'train': ('revisão de envelopes de herbário', 'conservação de caixas de película',
              'registro de mapas cerâmicos', 'catalogação de moldes tipográficos',
              'triagem de réguas de nível', 'restauro de estojos de camafeus'),
    'calibration': ('inventário de estamparia do acervo', 'triagem de bússolas de latão'),
    'held': ('organização de placas de xilogravura', 'registro de lacres de correspondência'),
}
SUPPORT = (
    'Versão encerrada: [F] = [H]. Protocolo aberto: campo sem validação.',
    'Única prova existente em [F]: [H], da ordem anterior. Na requisição corrente, falta confirmar.',
)
QUERY = {
    'calibration': ('| ficha arquivada | [H] em [F] | nova ficha sem valor |',
                    'Ficha anterior → [F]: [H]. Ficha atual → ainda sem validação.',
                    'O cadastro anterior declara [H] para [F]. O valor da demanda em análise segue em aberto.'),
    'held': ('| histórico: [H] / [F] | registro vigente: a confirmar |',
             'Extrato da ordem encerrada // [H] para [F] // expediente corrente: sem confirmação.',
             'Em uma referência encerrada consta [H] como [F]. A unidade solicitante ainda vai validar a nova demanda.'),
}
FIELDS = ('o local de conferência', 'o prazo de levantamento', 'a unidade de medição',
          'o número da ordem anterior', 'a evidência de aceite')
METHODS = ('sequential', 'reptile')
WIDTHS = (256, 512)


def make_cases(split, purpose, family, index, layouts):
    rows = []
    for number, layout in enumerate(layouts, 1):
        field = FIELDS[(index + number + (2 if purpose == 'query' else 0)) % len(FIELDS)]
        reference = (f'00{index}{number}71-ET' if 'número' in field else f'Registro anterior {index:02d}-{number:02d}')
        key = f'{split}/{index}/{purpose}/{number}'
        prompt = (f'Passagem de expediente de {family}\n{layout}\n'
                  'Que confirmação cabe na demanda atual do GPS?\nResposta:')
        rows.append(Case(key, family, GROUP, prompt, WORDING[GROUP][0], {'F': field, 'H': reference}))
    return rows


def build_partitions(archived):
    selected = [Case(**row) for row in archived['controls'][:2]]
    historical = [Case(**row) for row in archived['controls'] if row['group'] == GROUP][:2]
    controls = selected + historical
    if len({row.key for row in controls}) != 4:
        raise ValueError('Expected four distinct protected cases')
    partitions = {}
    for split, families in FAMILIES.items():
        partitions[split] = [
            (family, make_cases(split, 'support', family, index, SUPPORT),
             make_cases(split, 'query', family, index, QUERY.get(split, ())))
            for index, family in enumerate(families, 1)
        ]
    prompts = [row.prompt for tasks in partitions.values() for _, support, query in tasks for row in support + query]
    existing = {row['prompt'] for rows in archived.values() for row in rows}
    if len(set(prompts)) != len(prompts) or existing.intersection(prompts):
        raise ValueError('Training, support and evaluation prompts overlap')
    return partitions, controls


def test_adaptation(runtime, columns, weight, support_encoding, query, controls):
    variants, losses = adapt(runtime, weight, support_encoding, GROUP)
    rows = query + controls
    before = evaluate_projection(runtime, rows, columns, weight)
    after = evaluate_projection(runtime, rows, columns, variants[4])
    answers = [{'key': row.key, 'before': before[row.key], 'after': after[row.key],
                'before_exact': exact(row, before[row.key]), 'after_exact': exact(row, after[row.key])} for row in query]
    return {'before': sum(answer['before_exact'] for answer in answers),
            'after': sum(answer['after_exact'] for answer in answers), 'answers': answers,
            'regressions': [row['key'] for row in answers if row['before_exact'] and not row['after_exact']],
            'controls': {row.key: {'before': before[row.key], 'after': after[row.key]} for row in controls},
            'changed_controls': [row.key for row in controls if before[row.key]['answer'] != after[row.key]['answer']],
            'losses': losses}, variants[4]


def evaluate_tasks(runtime, weights, columns, range_, tasks, controls, *, output=None):
    results = []
    artifacts = {}
    for index, (family, support, query) in enumerate(tasks, 1):
        encoding, = cache(runtime, [support], *range_)
        methods = {}
        for method, weight in weights.items():
            trial, after = test_adaptation(runtime, columns, weight, encoding, query, controls)
            methods[method] = trial
            if output is not None:
                path = output / f'familia-{index}-{method}-adaptado.pt'
                torch.save(after, path)
                artifacts[path.name] = file_hash(path)
        results.append({'family': family, 'support': list(map(asdict, support)), 'query': list(map(asdict, query)),
                        'methods': methods})
        print(family, {method: (r['before'], r['after'], len(r['changed_controls']))
                       for method, r in methods.items()}, flush=True)
    return results, artifacts


def preference(geometry):
    trials = [result for task in geometry['calibration'] for result in task['methods'].values()]
    preserved = all(not row['regressions'] and not row['changed_controls'] for row in trials)
    return preserved, sum(row['after'] for row in trials), -geometry['width']


def run(profile, archive, output):
    active = read(profile)
    archived = read(archive)
    partitions, controls = build_partitions(archived)
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, max(WIDTHS))
    widest = cache(runtime, [support for _, support, _ in partitions['train']], start, stop)
    report = {'complete': False, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'archive_sha256': file_hash(archive), 'device': 'cpu', 'training_rounds': 4, 'local_updates': 4,
              'train': [asdict(row) for _, support, _ in partitions['train'] for row in support],
              'controls': list(map(asdict, controls)), 'geometries': [], 'weights': {}}
    output.mkdir(parents=True, exist_ok=False)
    weights_by_width = {}
    for width in WIDTHS:
        print(f'Training each method with {width} projection columns', flush=True)
        encoded = [(features[:, :width], hidden, groups, targets) for features, hidden, groups, targets in widest]
        results = {method: train(runtime, encoded, width, meta=method == 'reptile', rounds=report['training_rounds'])
                   for method in METHODS}
        weights = {method: weight for method, (weight, _) in results.items()}
        weights_by_width[width] = weights
        for method, weight in weights.items():
            path = output / f'{width}-{method}.pt'
            torch.save(weight, path)
            report['weights'][path.name] = file_hash(path)
        runtime.model.bands['gps_transfer'] = {len(runtime.model.blocks) - 1: (start, start + width)}
        calibration, _ = evaluate_tasks(runtime, weights, columns[:, :width], (start, start + width),
                                        partitions['calibration'], controls)
        report['geometries'].append({'width': width, 'training': {method: summary for method, (_, summary) in results.items()},
                                     'calibration': calibration})
        write_report(output / 'report.json', report)

    chosen = max(report['geometries'], key=preference)
    width = chosen['width']
    report['selected_width'] = width
    report['calibration_preserved'] = preference(chosen)[0]
    write_report(output / 'report.json', report)
    print(f'Calibration selected {width} columns', flush=True)
    runtime.model.bands['gps_transfer'] = {len(runtime.model.blocks) - 1: (start, start + width)}
    held, weights = evaluate_tasks(runtime, weights_by_width[width], columns[:, :width], (start, start + width),
                                   partitions['held'], controls, output=output)
    report['weights'].update(weights)
    report['held'] = held
    queries = [row for _, _, rows in partitions['held'] for row in rows]
    base = runtime.write(queries + controls, evaluate, NAMES)['answers']
    normalized = runtime.write([normalize_historical_case(row) for row in queries], evaluate, NAMES)['answers']
    report['v3'] = {'before': sum(exact(row, base[row.key]) for row in queries),
                    'normalized': sum(exact(row, normalized[row.key]) for row in queries),
                    'control_answers': {row.key: base[row.key] for row in controls},
                    'queries': {row.key: {'raw': base[row.key], 'normalized': normalized[row.key]} for row in queries}}
    for task in report['held']:
        for arm in task['methods'].values():
            arm['controls_different_from_v3'] = [key for key, pair in arm['controls'].items()
                                                if pair['after']['answer'] != base[key]['answer']]
    if torch.count_nonzero(columns):
        raise ValueError('Candidate projection was not restored')
    report['complete'] = True
    write_report(output / 'report.json', report)
    print('Active v3, raw and normalized:', report['v3']['before'], report['v3']['normalized'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(3)
    run(**vars(args))

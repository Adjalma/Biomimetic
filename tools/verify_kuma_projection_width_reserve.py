"""Compare archived projection widths on untouched historical-writing families."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import exact
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_projection_evolution import METHODS, WIDTHS, make_cases
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = ('acondicionamento de matrizes de selos', 'triagem de álbuns de inventário',
            'revisão de caixas de instrumentos topográficos')
LAYOUTS = (
    'Ficha encerrada > [F]: [H]. Ficha em andamento > aguarda a informação atual.',
    'Anotação do serviço anterior: [H]. Campo correspondente: [F]. Na ordem de hoje o campo segue vazio.',
    'A equipe registra [H] como histórico de [F]. A confirmação para esta contratação ainda está pendente.',
)


def run(profile, source, output, *, competing_from=None):
    active, history = read(profile), read(source)
    if (not history['complete'] or not history['fictional'] or history['promoted']
            or history['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the original projection geometry experiment')
    known = {row['family'] for row in history['train'] + history['controls']}
    known.update(row['family'] for geometry in history['geometries'] for row in geometry['calibration'])
    known.update(row['family'] for row in history['held'])
    if known.intersection(FAMILIES):
        raise ValueError('A new query family appeared in the training or calibration')
    queries = [row for index, family in enumerate(FAMILIES, 21)
               for row in make_cases('reserve', 'query', family, index, LAYOUTS)]
    controls = [Case(**row) for row in history['controls']]
    competing = {}
    if competing_from is not None:
        reserve = read(competing_from)
        if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                or reserve['source_sha256'] != file_hash(source)
                or [row['case'] for row in reserve['results']['v3']['cases']] != list(map(asdict, queries))):
            raise ValueError('Expected the original matched width reserve')
        for index, row in enumerate(queries, 1):
            foreign, draft = f'CX-{index:02d}-OUTRA', f'PV-{index:02d}-MINUTA'
            prompt = row.prompt.replace('\nQue confirmação',
                f'\nO valor {foreign} pertence a uma ordem de outro serviço. '
                f'A minuta em análise sugere {draft}, sem validação. '
                'Os marcadores [F] e [H] identificam a referência histórica selecionada.\nQue confirmação')
            competing[row.key] = (foreign, draft)
            queries[index - 1] = replace(row, prompt=prompt)
    rows = queries + controls
    runtime = UnifiedKuma.from_profile(profile, active)
    native = runtime.write(rows, evaluate, NAMES)['answers']
    normalized = runtime.write([normalize_historical_case(row) for row in queries] + controls, evaluate, NAMES)['answers']
    start, _, columns = add_candidate(runtime, max(WIDTHS))
    outputs = {'v3': native, 'v3_normalized': normalized}
    for width in WIDTHS:
        runtime.model.bands['gps_transfer'] = {len(runtime.model.blocks) - 1: (start, start + width)}
        for method in METHODS:
            name = f'{width}-{method}'
            path = source.with_name(name + '.pt')
            if file_hash(path) != history['weights'][path.name]:
                raise ValueError(f'Archived projection differs: {path.name}')
            weights = torch.load(path, map_location='cpu', weights_only=True)
            outputs[name] = evaluate_projection(runtime, rows, columns[:, :width], weights)
    results = {}
    for name, predictions in outputs.items():
        cases = []
        for row in queries:
            response = predictions[row.key]
            controls_for_row = competing.get(row.key, ())
            copied_other_value = any(value in (response['answer'] or '') for value in controls_for_row)
            case = {'case': asdict(row), 'response': response, 'exact': exact(row, response) and not copied_other_value}
            if competing_from is not None:
                case.update(other_values=list(controls_for_row), copied_other_value=copied_other_value)
            cases.append(case)
        changed = [row.key for row in controls if native[row.key]['answer'] != predictions[row.key]['answer']]
        results[name] = {'correct': sum(row['exact'] for row in cases), 'cases': cases, 'changed_controls': changed}
        print(name, results[name]['correct'], len(queries), changed, flush=True)
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'weights': {f'{width}-{method}.pt': history['weights'][f'{width}-{method}.pt']
                          for width in WIDTHS for method in METHODS},
              'families': list(FAMILIES), 'controls': list(map(asdict, controls)), 'results': results}
    if competing_from is not None:
        report['competing_from_sha256'] = file_hash(competing_from)
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--competing-from', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

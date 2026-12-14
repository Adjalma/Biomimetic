"""Compare archived training gains and formatting on new historical-reference families."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate, score
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = ('restauro de cartas celestes', 'inventário de fichários de música',
            'guarda de escantilhões de madeira', 'organização de fichas de botânica')
FORMS = {
    'table': 'Registro de {family}, ficha {ref}.\n| Campo | Documento encerrado | Demanda corrente |\n'
             '| [F] | [H] | aguardando validação |',
    'prose': 'Registro de {family}, ficha {ref}.\nO documento encerrado registra [H] para [F]. '
             'A demanda corrente aguarda validação.',
}
GROUP = NAMES.index('historic')
COMPACT_FAMILIES = ('restauro de caixas de luz', 'inspeção de gavetas de mineralogia',
                    'inventário de fichas de gravação', 'catalogação de papéis de traçado')
COMPACT_FORMS = {
    'table': 'Termo de transição da equipe para {family}\n'
             '| ficha {ref} | Anexo encerrado: [H] para [F]. O processo corrente segue sem valor validado. |',
    'prose': 'Termo de transição da equipe para {family}\n'
             'Ficha {ref}. Anexo encerrado: [H] para [F]. O processo corrente segue sem valor validado.',
}


def examples(*, compact=False):
    families, forms = (COMPACT_FAMILIES, COMPACT_FORMS) if compact else (FAMILIES, FORMS)
    question = 'Que retorno cabe no GPS?' if compact else 'Que confirmação precisa ser solicitada?'
    for index, family in enumerate(families, 1):
        for variant, (field, old) in enumerate((('o número da ordem de serviço', f'0008{index}07-R'),
                                                ('o prazo de guarda', f'{12 + index} dias após a vistoria'),
                                                ('o local de triagem', f'Sala Cobalto {index}')), 1):
            for style, heading in forms.items():
                case_id = f'{index:02d}-{variant:02d}'
                prompt = heading.format(family=family, ref=case_id)
                yield style, Case(f'{style}-{case_id}', family, GROUP,
                                  f'{prompt}\n{question}\nResposta:',
                                  WORDING[GROUP][0], {'F': field, 'H': old})


def run(profile, archive, previous, output, *, compact=False):
    active = read(profile)
    gpu, proof, prior = (read(path) for path in (archive / 'report.json', archive / 'reconstruction.json', previous))
    if (not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']
            or proof['active_source_sha256'] != active['checkpoint_sha256']
            or proof['reconstructed_sha256'] != gpu['checkpoint_sha256'] or gpu['status'] != 'complete'):
        raise ValueError('Expected the archived matched transfer weights for the active checkpoint')
    corpus = read(archive / 'cases.json')
    controls = [Case(**row) for row in corpus['controls'][:8]]
    partitions = {style: [] for style in FORMS}
    for style, row in examples(compact=compact):
        partitions[style].append(row)
    rows = [case for values in partitions.values() for case in values]
    archived_prompts = {row['prompt'] for values in corpus.values() for row in values}
    if compact:
        archived_prompts.update(row['prompt'] for values in prior['partitions'].values() for row in values)
    if len(controls) != 8 or len({row.prompt for row in rows}) != len(rows) or any(row.prompt in archived_prompts for row in rows):
        raise ValueError('Prospective prompts must stay separate from the GPU archive')
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, 512)
    if [start, stop] != gpu['band']:
        raise ValueError('Unexpected projection geometry')
    report = {'complete': False, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'gpu_sha256': file_hash(archive / 'report.json'),
              'partitions': {key: [asdict(row) for row in values] for key, values in partitions.items()},
              'summary': {}, 'answers': {}, 'controls': {}}
    if compact:
        report['compact'] = True
    reference = runtime.write(rows + controls, evaluate, NAMES)['answers']
    report['answers']['active'] = reference
    table = partitions['table']
    missed = [row for row in table if reference[row.key]['answer'] is None]
    normalized_rows = [normalize_historical_case(replace(row, key=f'normalized-{row.key}')) for row in missed]
    normalized = runtime.evaluate_writer(normalized_rows, evaluate) if missed else {}
    report['normalization'] = {'before': len(table) - len(missed),
                               'after': len(table) - len(missed) + sum(row['answer'] is not None for row in normalized.values()),
                               'answers': normalized}
    for name in partitions:
        report['summary'][name] = {'cases': len(partitions[name]),
                                   'active': sum(reference[row.key]['answer'] is not None for row in partitions[name])}
    for method in ('sequential', 'reptile'):
        weights_path = archive / f'{method}.pt'
        if file_hash(weights_path) != gpu['arms'][method]['weights_sha256']:
            raise ValueError(f'Invalid archived projection: {method}')
        weights = torch.load(weights_path, map_location='cpu', weights_only=True)
        if weights.shape != columns.shape or not torch.isfinite(weights).all():
            raise ValueError(f'Invalid archived projection tensor: {method}')
        for name, cases in partitions.items():
            result = score(runtime, cases, reference, columns, weights)
            report['summary'][name][method] = result['correct']
            report['answers'].setdefault(method, {}).update(result['changes'])
        report['controls'][method] = score(runtime, controls, reference, columns, weights)
        write_report(output, report)
        print(method, report['summary'], flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('The candidate projection was not restored')
    report['complete'] = True
    write_report(output, report)
    print('Table normalization', report['normalization']['before'], report['normalization']['after'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--compact', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

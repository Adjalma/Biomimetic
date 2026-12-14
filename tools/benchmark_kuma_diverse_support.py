"""Check whether equal-size support from two families helps a third family."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import exact
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_projection_evolution import make_cases, test_adaptation
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_kuma_unified import cache
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RESERVE = ('inventário de discos de aferição', 'acondicionamento de matrizes de couro')
LAYOUTS = (
    'Expediente encerrado / [F]: [H]. Expediente em análise / campo para validar.',
    'Quadro de rastreio | origem: demanda finalizada | campo: [F] | valor: [H] | nova demanda sem confirmação.',
    'Salvo para consulta: [H] como [F] no arquivo anterior. Falta verificar se vale para a nova contratação.',
)
REPLICATION = ('conservação de bandejas de chaves', 'indexação de plantas de fundição')
REPLICATION_LAYOUTS = (
    'Ata de revisão | [H] consta em [F] | origem: contratação fechada | nova contratação: sem validação.',
    'Processo anterior, valor arquivado [H] do campo [F]. Protocolo corrente, sem confirmação formal.',
    'A ficha encerrada trouxe [H] em [F]. A área técnica ainda vai confirmar esse dado para a nova ordem.',
)


SUPPORT_LAYOUTS = (
    '| origem: ordem encerrada | campo: [F] | referência: [H] | situação: confirmar na demanda atual |',
    'Memória do serviço anterior. A equipe anotou [H] como [F]. O responsável pela contratação atual ainda precisa validar.',
)


def run(profile, source, output, *, formats=False, replicate=False):
    active, old = read(profile), read(source)
    if (not old['complete'] or old['promoted'] or not old['fictional']
            or old['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected a finished architecture comparison on the active checkpoint')
    width = old['selected_width']
    selected, = [row for row in old['geometries'] if row['width'] == width]
    supports = [[Case(**row) for row in task['support']] for task in selected['calibration']]
    first, second = supports
    support_modes = {'single_family': first, 'mixed_families': [first[0], second[1]]}
    if formats:
        matched = support_modes['mixed_families']
        reformatted = [replace(row, prompt='\n'.join((row.prompt.splitlines()[0], layout, *row.prompt.splitlines()[2:])))
                       for row, layout in zip(matched, SUPPORT_LAYOUTS, strict=True)]
        if any(old_row.prompt == new_row.prompt for old_row, new_row in zip(matched, reformatted, strict=True)):
            raise ValueError('The format condition requires different presentation of the same evidence')
        support_modes = {'original_formats': matched, 'mixed_formats': reformatted}
    families = REPLICATION if replicate else RESERVE
    layouts = REPLICATION_LAYOUTS if replicate else LAYOUTS
    split = 'replication' if replicate else 'reserve'
    held = [row for index, family in enumerate(families, 1)
            for row in make_cases(split, 'query', family, index + 10, layouts)]
    controls = [Case(**row) for row in old['controls']]
    archived_prompts = {row['prompt'] for task in selected['calibration'] + old['held']
                        for phase in ('support', 'query') for row in task[phase]}
    archived_prompts.update(row['prompt'] for row in old['train'] + old['controls'])
    if archived_prompts.intersection(row.prompt for row in held):
        raise ValueError('The new reserve overlaps the previous experiment')
    root = output.parent
    root.mkdir(parents=True, exist_ok=False)
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, width)
    encoded = dict(zip(support_modes, cache(runtime, support_modes.values(), start, stop), strict=True))
    base = runtime.write(held + controls, evaluate, NAMES)['answers']
    report = {'complete': False, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'width': width, 'support_examples': 2, 'updates': old['local_updates'],
              'support': {label: [row.key for row in rows] for label, rows in support_modes.items()},
              'families': list(families), 'v3': sum(exact(row, base[row.key]) for row in held),
              'cases': len(held), 'methods': {}, 'weights': {}}
    if formats:
        report['formats'] = {label: [asdict(row) for row in rows] for label, rows in support_modes.items()}
        report['held'] = list(map(asdict, held))
    if replicate:
        report['replication'] = True
    for method in ('sequential', 'reptile'):
        filename = f'{width}-{method}.pt'
        source_weight = source.with_name(filename)
        if file_hash(source_weight) != old['weights'][filename]:
            raise ValueError(f'Unexpected matching projection {filename}')
        initial = torch.load(source_weight, map_location='cpu', weights_only=True)
        if initial.shape != columns.shape or not torch.isfinite(initial).all():
            raise ValueError(f'Invalid projection {filename}')
        results = {}
        for mode, features in encoded.items():
            trial, weights = test_adaptation(runtime, columns, initial, features, held, controls)
            trial['controls_different_from_v3'] = [key for key, values in trial['controls'].items()
                                                  if values['after']['answer'] != base[key]['answer']]
            filename = f'{method}-{mode}.pt'
            torch.save(weights, root / filename)
            report['weights'][filename] = file_hash(root / filename)
            results[mode] = trial
            print(method, mode, trial['before'], '->', trial['after'], '/', len(held), flush=True)
        report['methods'][method] = results
        write_report(output, report)
    if torch.count_nonzero(columns):
        raise ValueError('The experimental bands were not restored')
    report['complete'] = True
    write_report(output, report)
    print('Active v3:', report['v3'], '/', len(held), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--formats', action='store_true')
    parser.add_argument('--replicate', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

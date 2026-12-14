"""Compare matched projection updates for grounded identity-conflict wording."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate, score
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate
from tools.train_kuma_unified import cache, make_schedule, train
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = {
    'train': ('vitrines iluminadas', 'coletores de amostra', 'câmaras de inspeção', 'painéis de ensaio',
              'motores de bancada', 'gavetas de acervo', 'calhas de laboratório', 'prateleiras técnicas'),
    'calibration': ('portões de inventário', 'bancadas de triagem', 'estufas de conservação'),
    'held': ('racks de documentação', 'válvulas de demonstração', 'suportes de exposição',
             'reservatórios de teste', 'luminárias de auditório', 'filtros de oficina'),
}
PROMPTS = {
    'train': ('Consulta técnica de {family}. Item {item}.\nA ET confirma [A] para [F]. A PPU apresenta [B].\nIndique a divergência.\nResposta:',
              'Revise {family}, item {item}.\nPara [F], o documento técnico informa [A] e a proposta contém [B].\nAnote o que revisar.\nResposta:'),
    'calibration': ('Ficha documental de {family}. Registro {item}.\n[F] mudou entre as fontes. ET: [A]. PPU: [B].\nEscreva a orientação.\nResposta:',),
    'held': ('Registro de conferência de {family}, item {item}.\nA evidência da seção 6 para [F] é [A]. A linha da PPU informa [B].\nQue conferência falta?\nResposta:',
             'PARECER DOCUMENTAL | {family} | {item}\nAnexos comparados: [A] na ET, [B] na PPU, ambos para [F].\nRedija o pedido de revisão.\nResposta:'),
}


def rows(split):
    group = NAMES.index('conflict')
    for index, family in enumerate(FAMILIES[split], 1):
        for repeat in range(8):
            item = f'{index}.{repeat + 1:02d}'
            field = ('o equipamento', 'o local de execução')[repeat % 2]
            a = f'{split.upper()}-ET-{index:02d}{repeat:02d}'
            b = f'{split.upper()}-PPU-{index:02d}{repeat:02d}'
            values = {'F': field, 'A': f'o código da ET, {a}', 'B': f'o código da PPU, {b}'}
            prompt = PROMPTS[split][repeat % len(PROMPTS[split])].format(family=family, item=item)
            yield Case(f'identity-{split}-{item}', family, group, prompt, WORDING[group][repeat % 2], values)


def run(checkpoint, source, output, *, device='cuda', rounds=3):
    output.mkdir(parents=True, exist_ok=True)
    origin = read(source)
    partitions = {split: list(rows(split)) for split in FAMILIES}
    partitions['controls'] = [Case(**row) for row in origin['protected']]
    replay = list({row['prompt']: Case(**row) for row in origin['training'][0]}.values())
    all_rows = [row for group in (*partitions.values(), replay) for row in group]
    if len({row.prompt for row in all_rows}) != len(all_rows) or len(partitions['controls']) != 40:
        raise ValueError('Training and retention partitions must stay separate')
    write_report(output / 'cases.json', {name: [asdict(row) for row in values]
                                         for name, values in {**partitions, 'replay': replay}.items()})
    runtime = UnifiedKuma(checkpoint, device=device)
    report = {'checkpoint_sha256': file_hash(checkpoint), 'device': device, 'status': 'baseline',
              'cuda_devices': [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())],
              'baseline': {}, 'arms': {}, 'promoted': False}
    report_path = output / 'report.json'
    reference = {}
    for split in ('calibration', 'held', 'controls'):
        data = partitions[split]
        original = runtime.write(data, evaluate, NAMES)['answers']
        reference.update(original)
        report['baseline'][split] = {'cases': len(data), 'correct': sum(value['answer'] is not None for value in original.values())}
        print('baseline', split, report['baseline'][split], flush=True)
    write_report(report_path, report)
    start, stop, columns = add_candidate(runtime, 512)
    report['band'] = [start, stop]
    schedule = cache(runtime, make_schedule(partitions['train'], replay), start, stop)
    for method in ('sequential', 'reptile'):
        weights, stats = train(runtime, schedule, stop - start, meta=method == 'reptile', rounds=rounds)
        artifact = output / f'{method}.pt'
        torch.save(weights.cpu(), artifact)
        metrics = {split: score(runtime, partitions[split], reference, columns, weights)
                   for split in ('calibration', 'held', 'controls')}
        report['arms'][method] = {**stats, 'weights_sha256': file_hash(artifact), **metrics}
        write_report(report_path, report)
        print(method, {split: (value['correct'], value['cases']) for split, value in metrics.items()}, flush=True)
    candidates = [method for method, trial in report['arms'].items()
                  if trial['calibration']['correct'] > report['baseline']['calibration']['correct']
                  and trial['held']['correct'] > report['baseline']['held']['correct']
                  and not trial['controls']['changes']]
    report.update(status='complete', eligible_for_release_check=candidates)
    write_report(report_path, report)
    return report


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('checkpoint', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--rounds', type=int, default=3)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

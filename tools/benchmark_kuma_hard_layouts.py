"""Measure few-shot adaptation on new ET/PPU wording with immutable replay controls."""

import argparse
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, examples
from tools.train_kuma_unified import cache, evaluate_arm, make_schedule, train
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import compare, read


GROUPS = ('conflict', 'incorporated', 'historic', 'acceptance_pending')
LAYOUTS = {
    'train': (
        ('Ocorrência de {family}\n{fact}', 'Cabimento para instrução técnica?'),
        ('Nota da área demandante de {family}\nRegistro atual={fact}', 'Encaminhamento proposto?'),
        ('Quadro de validação\nServiço={family}\nEvidência={fact}', 'Elabore o retorno para a equipe.'),
        ('Parecer preliminar • {family}\n{fact}', 'Redija a medida a registrar.'),
    ),
    'validation': (
        ('Dossiê fictício de {family}\n>> {fact}', 'Que passo deve constar do parecer?'),
        ('Durante o comitê de {family}, ficou anotado:\n{fact}', 'Registre a conclusão técnica para a revisão.'),
    ),
    'test': (
        ('ATA INTEGRADA DE REVISÃO\nEscopo: {family}\nExtrato autenticado: {fact}', 'O que vai para o despacho?'),
        ('Protocolo de saneamento para {family}, quadro de fatos\n| registro | {fact} |',
         'Como deve ficar a orientação da fiscalização?'),
    ),
}
FACTS = (
    'referência para [F] // já aceita [A] // novo texto [B] // pendência em aberto',
    'linha matriz [I] // tarefa auxiliar [S] // faz parte da entrega',
    'arquivo de outra contratação: [H] para [F] // confirmação para demanda atual ainda em aberto',
    'item [I] // ficha de medição no fluxo // documento de aceite sem confirmação',
)


def fixtures(seed, count, split):
    rows = []
    for index, row in enumerate(examples(seed, count, split)):
        state = NAMES[row.group]
        if state not in GROUPS:
            continue
        start, end = LAYOUTS[split][(index // len(NAMES) + row.group) % len(LAYOUTS[split])]
        fact = FACTS[GROUPS.index(state)]
        details = ('A equipe também tem documentos de outras demandas. Esses documentos são históricos, '
                   'e a orientação deve considerar somente o fato registrado no quadro abaixo.\n')
        prompt = details + start.format(family=row.family, fact=fact) + f'\n{end}\nResposta:'
        rows.append(replace(row, prompt=prompt))
    return rows


def merge_attempts(reference, retries):
    return {key: (retries.get(key, row) if row['answer'] is None else row)
            for key, row in reference.items()}


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    report_path = args.output / 'report.json'
    runtime = UnifiedKuma(args.checkpoint, device=args.device)
    digest = file_hash(args.checkpoint)
    origin = read(args.previous / 'kuma-500m-correcao/cases.json')
    replay = [Case(**row) for row in origin['training'][0]]
    controls = [Case(**row) for row in origin['protected']]
    training = fixtures(21311000, args.scenes, 'train')
    calibration = fixtures(21312000, 12, 'validation')
    held = fixtures(21313000, 18, 'test')
    partitions = {'train': training, 'replay': replay, 'protected': controls, 'calibration': calibration, 'held': held}
    hashes = [{row.prompt for row in rows} for rows in partitions.values()]
    if len(set.union(*hashes)) != sum(map(len, hashes)):
        raise ValueError('Prompts overlap across partitions')
    write_report(args.output / 'cases.json', {k: [asdict(row) for row in v] for k, v in partitions.items()})
    model = runtime.model
    left = max(stop for band in model.bands.values() for _, stop in band.values())
    width = min(1536, model.cfg.hidden - left)
    if width < 512:
        raise ValueError('Not enough unused width to test additional training')
    index = len(model.blocks) - 1
    if 'continued' in model.bands:
        raise ValueError('Use the unified parent before an experimental band is promoted')
    model.bands['continued'] = {index: (left, left + width)}
    layouts = controls + calibration
    base = runtime.write(layouts, evaluate, NAMES)['answers']
    report = {'status': 'calibrating', 'parent_sha256': digest, 'device': args.device,
              'train_cases': len(training), 'calibration_cases': len(calibration), 'arms': {},
              'reference': base, 'band': {'block': index, 'columns': [left, left + width]}}
    write_report(report_path, report)
    chosen = {}
    routes = {group: 'continued' for group in GROUPS}
    pending_calibration = [row for row in calibration if base[row.key]['answer'] is None]
    baseline_correct = len(calibration) - len(pending_calibration)
    print('Hard layouts baseline', baseline_correct, len(calibration), flush=True)
    episodes = cache(runtime, make_schedule(training, replay), left, left + width)
    for method in ('sequential', 'reptile'):
        weights, stats = train(runtime, episodes, width, meta=method == 'reptile', rounds=args.rounds)
        chosen[method] = weights
        outputs = evaluate_arm(runtime, pending_calibration, weights, routes)
        restored = merge_attempts(base, outputs)
        comparison = compare(base, restored, calibration)
        file = args.output / f'{method}.pt'
        torch.save(weights.cpu(), file)
        report['arms'][method] = {**stats, 'weights_sha256': file_hash(file),
                                  'calibration': comparison, 'retry_outputs': outputs}
        write_report(report_path, report)
        print(method, comparison['archived_correct'], comparison['correct'], flush=True)
    ranked = sorted(chosen, key=lambda name: (report['arms'][name]['calibration']['correct'], name == 'reptile'),
                    reverse=True)
    baseline = runtime.write(controls + held, evaluate, NAMES)['answers']
    pending = [row for row in held if baseline[row.key]['answer'] is None]
    if report['arms'][ranked[0]]['calibration']['correct'] > baseline_correct and pending:
        champion = ranked[0]
        updates = evaluate_arm(runtime, pending, chosen[champion], routes)
        decision = compare(baseline, merge_attempts(baseline, updates), held)
        report['test'] = {'method': champion, 'width': width, 'columns': [left, left + width],
                          'eligible_states': list(GROUPS), 'comparison': decision, 'candidates': updates,
                          'retention': compare(baseline, merge_attempts(baseline, updates), controls),
                          'positive_transfer': decision['correct'] > decision['archived_correct']}
    else:
        report['test'] = {'method': None, 'baseline_correct': len(held) - len(pending), 'cases': len(held)}
    report['status'] = 'complete'
    write_report(report_path, report)
    print('Hard layouts test', report['test'].get('comparison', report['test']), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('checkpoint', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--scenes', type=int, default=48)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    run(args)


if __name__ == '__main__':
    main()

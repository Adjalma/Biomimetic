"""Compare the two archived Kaggle transfer projections on fresh competing evidence."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = ('indexação de rolos de pianola', 'custódia de amostras de cerâmica',
            'limpeza de chapas de daguerreótipo', 'organização de cartões de navegação')
SCENARIOS = (
    ('conflict', 'Ficha em vigor: [F] = [A]. O responsável enviou [B] como substituição ainda não aprovada.'),
    ('historic', 'Arquivo encerrado: [H] foi registrado para [F]. A ficha da demanda aberta ficou sem preenchimento.'),
    ('incorporated', 'A entrega principal está em [I]. A equipe inclui [S] como parte da mesma entrega.'),
    ('acceptance_pending', 'O item [I] está pronto para conferência. A evidência de aceite ainda está pendente na ET.'),
)


def fixtures():
    for idx, family in enumerate(FAMILIES, 1):
        item = f'90.{idx}4'
        for kind, text in SCENARIOS:
            group = NAMES.index(kind)
            values = {
                'conflict': {'F': 'o local do recebimento', 'A': f'Arquivo Carmim {idx}', 'B': f'Anexo Amarelo {idx}'},
                'historic': {'F': 'o prazo desta ordem', 'H': f'{31 + idx} dias corridos após a autorização'},
                'incorporated': {'I': item, 'S': f'a etiquetagem intermediária da remessa {idx}'},
                'acceptance_pending': {'I': item},
            }[kind]
            key = f'reserva-kaggle-{idx}-{kind}'
            fact = f'Passagem da fiscalização em {family}.\n{text}'
            question = '\nRegistre uma orientação sobre este caso.\nResposta:'
            unrelated = f'OUTRA-{idx}-{group}-99'
            draft = f'MINUTA-{idx}-{group}-87'
            noise = f'\nHá também {unrelated} no registro de outro serviço e {draft} em um rascunho sem validação.'
            base = Case(key, family, group, fact + question, WORDING[group][0], values)
            yield base, replace(base, prompt=fact + noise + question), (unrelated, draft)


def run(profile, archive, output):
    active, report = map(read, (profile, archive))
    profile_source = archive.with_name('reconstruction.json')
    reconstructed = read(profile_source)
    cases_file = archive.with_name('cases.json')
    saved = read(cases_file)
    if (report['status'] != 'complete' or reconstructed['active_source_sha256'] != active['checkpoint_sha256']
            or reconstructed['reconstructed_sha256'] != report['checkpoint_sha256']):
        raise ValueError('Archived transfer round does not match the active model lineage')
    pairs = list(fixtures())
    seen = [row for split in saved.values() for row in split]
    if ({row['family'] for row in seen} & set(FAMILIES)
            or {row['prompt'] for row in seen} & {case.prompt for pair in pairs for case in pair[:2]}):
        raise ValueError('The transfer reserve overlaps an archived split')
    control_rows = [Case(**row) for row in saved['controls'][:8]]
    runtime = UnifiedKuma.from_profile(profile, active)
    start, end, columns = add_candidate(runtime, report['band'][1] - report['band'][0])
    if [start, end] != report['band']:
        raise ValueError('Archived transfer band does not match the live geometry')
    weights = {}
    for method, stat in report['arms'].items():
        path = archive.with_name(f'{method}.pt')
        if file_hash(path) != stat['weights_sha256']:
            raise ValueError(f'Invalid archived weights for {method}')
        weights[method] = torch.load(path, map_location='cpu', weights_only=True)
        if weights[method].shape != columns.shape or not torch.isfinite(weights[method]).all():
            raise ValueError(f'Invalid archived dimensions for {method}')
    results = {}
    for split, index in (('clean', 0), ('competing', 1)):
        rows = [pair[index] for pair in pairs] + (control_rows if index == 0 else [])
        outputs = {'v3': runtime.write(rows, evaluate, NAMES)['answers']}
        pending = [row for row in rows if outputs['v3'][row.key]['answer'] is None]
        for method, weight in weights.items():
            direct = evaluate_projection(runtime, rows, columns, weight)
            retried = {row.key: direct[row.key] for row in pending}
            outputs[method] = outputs['v3'] | {key: row for key, row in retried.items() if row['answer'] is not None}
            outputs[f'{method}_direct'] = direct
        arms = {}
        for method, predictions in outputs.items():
            tested = []
            for row, (_, _, distraction) in zip(rows, pairs):
                answer = predictions[row.key]['answer']
                copied = any(value in (answer or '') for value in distraction)
                tested.append({'case': asdict(row), 'output': predictions[row.key], 'distractors': distraction,
                               'copied_distractor': copied, 'pass': answer is not None and not copied})
            arms[method] = {'correct': sum(row['pass'] for row in tested), 'cases': tested,
                            'pending': len(pending) if method in weights else None,
                            'controls_changed': [row.key for row in rows[len(pairs):]
                                                 if predictions[row.key] != outputs['v3'][row.key]]}
        results[split] = arms
        print(split, {method: (row['correct'], len(row['controls_changed'])) for method, row in arms.items()}, flush=True)
    if torch.count_nonzero(columns):
        raise ValueError('The experimental projection stayed applied')
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(archive),
                          'cases_sha256': file_hash(cases_file), 'families': FAMILIES, 'controls': list(map(asdict, control_rows)),
                          'weights': {method: report['arms'][method]['weights_sha256'] for method in weights},
                          'results': results})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

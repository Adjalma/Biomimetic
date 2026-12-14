"""Measure historical-reference writing with realistic distractor records."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.gps_interview import recommend_interview_action
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_compact_few_shot import exact
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.kuma_gps_interview_writer import interview_case
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


EXAMPLES = (
    ('manutenção de peças de cenografia', 'serviceLocation', 'Oficina Jasmim', 'Sala Damasco', 'Sala Porcelana'),
    ('triagem de folhetos técnicos', 'serviceDuration', '13 dias úteis', '19 dias corridos', '22 dias corridos'),
    ('restauro de pastas de gravuras', 'sapContractNumber', '000626-X', '000626-Y', '000625-X'),
    ('conservação de catálogos minerais', 'measurement', 'ficha de conferência assinada', 'termo de recebimento', 'ata de conferência'),
    ('inventário de caixas de cerâmica', 'references', 'PA-001 ver. 02', 'PA-001 ver. 01', 'PA-010 ver. 02'),
    ('manutenção de suportes de tela', 'familyCode', '0073.01-A', '0073.10-A', '00073.01-A'),
)
LAYOUTS = (
    'Linha selecionada | expediente encerrado | [F] = [H] | conferida\n'
    'Documento alternativo | de outro objeto | {other} | sem vínculo\n'
    'Minuta da unidade | ainda em análise | {draft} | sem confirmação no pedido atual',
    'O quadro de consulta mostra uma referência de outra demanda: {other}. A minuta traz {draft}.\n'
    'Somente a fonte histórica selecionada vincula [H] a [F]. O processo atual aguarda confirmação.',
)


def cases():
    data = []
    for index, (family, field, value, other, draft) in enumerate(EXAMPLES, 1):
        action = recommend_interview_action(field, {'historical': {
            'value': value, 'source': f'ET fictícia histórica {index}', 'revision': f'R-{index:02d}',
        }})
        if action['action'] != 'confirm_historical_reference':
            raise ValueError('Expected a pending historical value')
        case = interview_case(action, {'family': family}, key=f'competition/{index}')
        facts = LAYOUTS[index % len(LAYOUTS)].format(other=other, draft=draft)
        prompt = f'Entrevista fictícia de {family}.\n{facts}\nQue retorno deve ser registrado?\nResposta:'
        data.append((replace(case, prompt=prompt), action, (other, draft)))
    return data


def summarize(rows, outputs):
    results = []
    for row, action, distractors in rows:
        outcome = outputs[row.key]
        answer = outcome['answer']
        distractor = any(value in (answer or '') for value in distractors)
        results.append({'case': asdict(row), 'action': action, 'distractors': distractors, 'output': outcome,
                        'distractor_returned': distractor, 'exact': exact(row, outcome) and not distractor})
    return {'exact': sum(row['exact'] for row in results),
            'refused': sum(row['output']['answer'] is None for row in results),
            'distractors': sum(row['distractor_returned'] for row in results), 'cases': results}


def run(profile, geometry, adapted, output):
    active, origin, source = map(read, (profile, geometry, adapted))
    if (not source['complete'] or not source['fictional'] or source['promoted']
            or source['source_sha256'] != file_hash(geometry)
            or source['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified sources of the archived projections')
    runtime = UnifiedKuma.from_profile(profile, active)
    _, _, columns = add_candidate(runtime, source['width'])
    data = cases()
    query = [row for row, _, _ in data]
    controls = [Case(**row) for row in origin['controls']]
    raw = runtime.write(query + controls, evaluate, NAMES)['answers']
    pending = [row for row in query if raw[row.key]['answer'] is None]
    revised = runtime.write([normalize_historical_case(row) for row in pending], evaluate, NAMES)['answers']
    normalized = raw | revised
    report = {'complete': False, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'geometry_sha256': file_hash(geometry), 'source_sha256': file_hash(adapted),
              'scope': 'Writing from an already selected historical record. The assessment does not extract fields from records.',
              'cases': len(query), 'controls': len(controls), 'methods': {}}
    report['v3_raw'] = summarize(data, raw)
    report['v3_normalized_retry'] = summarize(data, normalized)
    if not output.parent.is_dir():
        output.parent.mkdir(parents=True)
    write_report(output, report)
    print('V3 raw:', report['v3_raw']['exact'], 'normalized retry:', report['v3_normalized_retry']['exact'], flush=True)
    for method in ('sequential', 'reptile'):
        name = f'{method}-mixed_formats.pt'
        path = adapted.with_name(name)
        if file_hash(path) != source['weights'][name]:
            raise ValueError(f'Unexpected candidate weights: {name}')
        weight = torch.load(path, weights_only=True, map_location='cpu')
        if weight.shape != columns.shape or not torch.isfinite(weight).all():
            raise ValueError(f'Invalid candidate projection: {name}')
        measured = evaluate_projection(runtime, pending + controls, columns, weight)
        evaluated = raw | {row.key: measured[row.key] for row in pending}
        result = summarize(data, evaluated)
        result['weights_sha256'] = source['weights'][name]
        result['controls_changed'] = [row.key for row in controls if measured[row.key]['answer'] != raw[row.key]['answer']]
        report['methods'][method] = result
        print(method, result['exact'], '/', len(query), 'controls changed:', len(result['controls_changed']), flush=True)
        write_report(output, report)
    if torch.count_nonzero(columns):
        raise ValueError('The experimental weights were not cleared')
    report['complete'] = True
    write_report(output, report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'geometry', 'adapted', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

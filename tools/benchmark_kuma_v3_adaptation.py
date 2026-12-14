"""Compare few-shot transfer of the matched v3 Reptile and sequential projections."""

import argparse
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_few_shot import adapt
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, normalize_historical_case
from tools.train_kuma_unified import cache
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FORMATS = {
    'calibration': (
        ('historic', 'correspondência de suprimento',
         'O processo guarda apenas um valor anterior para [F]. Esse valor é [H]. A equipe deve confirmar o valor atual.'),
        ('incorporated', 'ficha de inspeção de oficina',
         'Identificação da entrega [I]. A tarefa [S] faz parte dessa entrega. Apresente a orientação para a planilha.'),
    ),
    'held': (
        ('historic', 'arquivo de vistorias do acervo',
         'No processo arquivado, [F] era [H]. O dado vigente continua em aberto. Que pergunta faz sentido neste ponto?'),
        ('incorporated', 'relato de conservação predial',
         'Identificador de referência [I]. A descrição confirma [S] como tarefa interna ao serviço. Que orientação fica registrada?'),
    ),
}
VALUES = {
    'historic': (
        {'F': 'a área de triagem', 'H': 'sala antiga do acervo'},
        {'F': 'o tempo de análise do lote', 'H': 'dez dias úteis'},
        {'F': 'a unidade vinculada ao serviço', 'H': 'conjunto'},
        {'F': 'a origem do comprovante', 'H': 'registro de inspeção do ciclo anterior'},
    ),
    'incorporated': (
        {'I': '3.11', 'S': 'a identificação do material catalogado'},
        {'I': '4.01', 'S': 'a conferência do estoque de pastas'},
        {'I': '2.12', 'S': 'a identificação dos arquivos sonoros'},
        {'I': '9.02', 'S': 'a verificação dos suportes para gravação'},
    ),
}
TARGETS = {
    'historic': 'O histórico registra [H] para [F]. Qual informação vale para a demanda atual?',
    'incorporated': 'A atividade [S] integra o item [I] e segue a medição da entrega principal.',
}
SUPPORT_LAYOUT = (
    'Informe apenas o encaminhamento sustentado pelo registro.',
    'Escreva a orientação em português usando os dados confirmados.',
    'Redija o próximo passo com base na origem do dado.',
    'Qual providência deve constar da nota de revisão?',
)
QUERY_LAYOUT = (
    'O que a fiscalização precisa anotar agora?',
    'Como levar esse estado à entrevista?',
    'Qual encaminhamento mantém a informação correta?',
    'Devolva a instrução para revisão da documentação.',
)


def tasks():
    for split, cases in FORMATS.items():
        for state, family, observation in cases:
            group = NAMES.index(state)
            viewed = []
            for part, styles in (('support', SUPPORT_LAYOUT), ('query', QUERY_LAYOUT)):
                for slot, style in enumerate(styles):
                    key = f'{split}-{state}-{part}-{slot}'
                    values = VALUES[state][slot]
                    if part == 'query':
                        values = {**values, 'H': f'{values["H"]} da revisão {slot + 1}'} if state == 'historic' else {
                            **values, 'I': f'12.0{slot + 1}'
                        }
                    if part == 'support':
                        prompt = f'Nota fictícia para {family} #{slot + 1}.\n{observation}\n{style}\nResposta:'
                    else:
                        prompt = (f'Documento de trabalho fictício para {family}.\n'
                                  f'Registro de entrada {slot + 5}\n{observation}\n{style}\nResposta:')
                    viewed.append(Case(key, family, group, prompt, TARGETS[state], values))
            yield split, state, viewed[:4], viewed[4:]


def score(outputs, rows):
    return sum(outputs[row.key]['answer'] is not None for row in rows)


def report_delta(before, after):
    kept = sum(row['answer'] is not None and after[key]['answer'] == row['answer'] for key, row in before.items())
    accepted = sum(row['answer'] is not None for row in before.values())
    return {'baseline': accepted, 'after': sum(item['answer'] is not None for item in after.values()),
            'retained': kept, 'lost_or_changed': accepted - kept}


def evaluate_band(runtime, rows, columns, weights):
    with torch.no_grad():
        columns.copy_(weights)
    return runtime.evaluate_writer(rows, evaluate, band='continued')


def run(args):
    metadata = read(args.profile)
    runtime = UnifiedKuma.from_profile(args.profile, metadata)
    gpu = read(args.kaggle / 'report.json')
    model = runtime.model
    block, (start, stop) = next(iter(model.bands['continued'].items()))
    columns = model.blocks[block].down.weight[:, start:stop]
    retained = columns.detach().clone()
    variants = {}
    for method in ('reptile', 'sequential'):
        path = args.kaggle / f'{method}.pt'
        if file_hash(path) != gpu['arms'][method]['weights_sha256']:
            raise ValueError(f'Unexpected {method} projection')
        variants[method] = torch.load(path, weights_only=True, map_location='cpu')
        if variants[method].shape != retained.shape:
            raise ValueError(f'Target width differs at {method}')
    if not torch.equal(variants['reptile'], retained):
        raise ValueError('The few-shot test requires the active v3 Reptile projection')
    archived = read(args.kaggle / 'cases.json')
    provenance = {row['prompt'] for rows in archived.values() for row in rows}
    bins = list(tasks())
    prompts = [row.prompt for _, _, support, query in bins for row in support + query]
    if len(set(prompts)) != len(prompts) or set(prompts) & provenance:
        raise ValueError('An adaptation example overlaps existing work')
    report = {'version': metadata['version'], 'sha256': metadata['checkpoint_sha256'], 'complete': False,
              'scope': 'Experimental adaptation on four support examples, two fictional held families.',
              'calibration': {}, 'held': {}, 'selection': {}}
    write_report(args.output, report)
    for split, state, support, query in bins:
        controls = [Case(**item) for item in archived['protected'] if NAMES[item['group']] == state][:2]
        query_and_controls = query + controls
        group = NAMES.index(state)
        encoding, = cache(runtime, [support], start, stop)
        task = {
            'support': [asdict(item) for item in support], 'query': [asdict(item) for item in query],
            'controls': [asdict(item) for item in controls], 'methods': {},
        }
        try:
            if state == 'historic':
                normal = runtime.evaluate_writer([normalize_historical_case(row) for row in query], evaluate)
                task['normalized_base_without_adaptation'] = {'correct': score(normal, query), 'outputs': normal}
            for method, initial in variants.items():
                weights, losses = adapt(runtime, initial, encoding, group)
                baseline = evaluate_band(runtime, query_and_controls, columns, initial)
                accepted_control = {row.key: baseline[row.key] for row in controls}
                accepted_query = {row.key: baseline[row.key] for row in query}
                doses = (1, 4) if split == 'calibration' else (report['selection'][state][method],)
                result = {}
                for dose in doses:
                    test = baseline if not dose else evaluate_band(runtime, query_and_controls, columns, weights[dose])
                    result[str(dose)] = {
                        'query': report_delta(accepted_query, {row.key: test[row.key] for row in query}),
                        'control': report_delta(accepted_control, {row.key: test[row.key] for row in controls}),
                        'outputs': test,
                    }
                task['methods'][method] = {'baseline': baseline, 'doses': result, 'support_loss': losses}
                if split == 'calibration':
                    improved = [(entry['query']['after'] - entry['query']['baseline'], -int(dose))
                                for dose, entry in result.items()
                                if not entry['control']['lost_or_changed'] and not entry['query']['lost_or_changed']
                                and entry['query']['after'] > entry['query']['baseline']]
                    report['selection'].setdefault(state, {})[method] = -max(improved)[1] if improved else 0
        finally:
            with torch.no_grad():
                columns.copy_(retained)
        report[split][state] = task
        write_report(args.output, report)
        print(split, state, {method: {dose: result['query'] for dose, result in entry['doses'].items()}
                             for method, entry in task['methods'].items()}, flush=True)
    report['complete'] = True
    write_report(args.output, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for path in ('profile', 'kaggle', 'output'):
        parser.add_argument(path, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(3)
    run(args)


if __name__ == '__main__':
    main()

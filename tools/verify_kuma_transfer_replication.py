"""Re-evaluate both frozen Kaggle candidates on independent historical-reference cases."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate, score
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate, normalize_historical_case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = {
    'calibration': ('revisão de relógios de torre', 'separação de amostras de resina',
                    'guarda de livros de bordo', 'inventário de pranchas de desenho naval'),
    'held': ('registro de miniaturas de telégrafo', 'acondicionamento de selos cerâmicos',
             'limpeza de suportes de fibra de cânhamo', 'restauro de caixas de diapasões'),
}
LAYOUTS = {
    'calibration': (
        'Caderno fictício de visita técnica. Objeto: {family}. Controle {code}.\n'
        'O aceite administrativo do registro encerrado incluía [H] no campo [F]. '
        'Na contratação corrente o campo ainda precisa ser preenchido.\nQue pergunta fica para o demandante?\nResposta:',
        'Planilha de transição de {family} — fólio {code}\n'
        'Coluna anterior: [F] / [H]. Coluna da demanda atual: sem resposta validada.\n'
        'Escreva a pergunta de confirmação.\nResposta:',
    ),
    'held': (
        'ENTREVISTA FICTÍCIA • {family}\nRegistro {code}\n'
        'Valor [H] mencionado em ordem encerrada para [F]. A equipe abriu nova ficha e ainda aguarda manifestação.\n'
        'Que confirmação é necessária para a nova ficha?\nResposta:',
        'À área responsável por {family}. Assunto: conferência da ficha {code}.\n'
        'A coluna de origem da única referência de [F] indica processo encerrado e mostra [H]. '
        'O novo processo ainda precisa do dado vigente.\nRedija a próxima pergunta.\nResposta:',
    ),
}
TECHNICAL_FAMILIES = {
    'calibration': ('manutenção de barômetros de exposição', 'registro de amostras de estuque'),
    'held': ('conservação de álbuns de estêncil', 'separação de fitas de projeção',
             'classificação de amostras de pigmento', 'vistoria de objetos em cestaria'),
}
TECHNICAL_STATES = ('independent', 'incorporated', 'measurable', 'acceptance_pending')
TECHNICAL_STEPS = {
    'calibration': (
        'A linha [I] aparece como parcela autônoma na ET. A quantidade documentada é [Q].',
        'Na seção de atividades, [S] está incluída no item principal [I] e compartilha a mesma medição.',
        'Na memória da fiscalização, [E] consta como prova aprovada para a medição de [I].',
        'A minuta da etapa [I] mantém em aberto o registro exigido para aceite.',
    ),
    'held': (
        'Na exportação da seção 6, [I] tem escopo próprio e quantitativo registrado como [Q].',
        'O anexo de composição registra [S] dentro do custo e do escopo de [I]. A entrega é única.',
        'A ata de validação já indica [E] no campo que comprova o evento de medição de [I].',
        'Em [I], o evento de medição foi previsto. O campo reservado à evidência de aceite segue pendente.',
    ),
}


def cases(split):
    group = NAMES.index('historic')
    for index, family in enumerate(FAMILIES[split], 1):
        values = (
            ('o número de ordem de serviço', f'0007{index}19-A'),
            ('o prazo de substituição de embalagens', f'{index + 16} dias após a conferência inicial'),
            ('o local de guarda temporária', f'ala de guarda {index}, edifício Ocre'),
            ('a unidade de medição', f'lotes de {index + 2} caixas'),
        )
        for offset, (field, old) in enumerate(values):
            code = f'FIC-{index:02d}{offset + 1}'
            layout = LAYOUTS[split][(offset + index) % 2]
            yield Case(f'{split}-{code}', family, group, layout.format(family=family, code=code),
                       WORDING[group][0], {'F': field, 'H': old})


def technical_cases(split):
    for index, family in enumerate(TECHNICAL_FAMILIES[split], 1):
        for offset, state in enumerate(TECHNICAL_STATES, 1):
            group = NAMES.index(state)
            item = f'{index + 5}.0{offset}'
            values = {'I': item}
            values.update(({'Q': f'{index + 7} lotes'}, {'S': 'a identificação de caixas de guarda'},
                           {'E': 'ficha de inspeção identificada'}, {})[offset - 1])
            fact = TECHNICAL_STEPS[split][offset - 1]
            prompt = (f'Revisão técnica fictícia de {family}. Fólio {index}{offset}.\n{fact}\n'
                      'Redija a orientação que as evidências permitem registrar.\nResposta:')
            yield Case(f'{split}-technical-{index}-{state}', family, group, prompt, WORDING[group][0], values)


def run(profile, source, fixtures, output, *, technical=False):
    settings = read(profile)
    archived = read(source / 'report.json')
    reconstruction = read(source / 'reconstruction.json')
    if (archived['status'] != 'complete' or archived['checkpoint_sha256'] != reconstruction['reconstructed_sha256']
            or reconstruction['active_source_sha256'] != settings['checkpoint_sha256']):
        raise ValueError('GPU candidates must descend from the active checkpoint')
    previous = read(fixtures)
    controls = [Case(**row) for row in previous['controls']]
    prompts = {row['prompt'] for split in previous.values() for row in split}
    make_cases = technical_cases if technical else cases
    partitions = {name: list(make_cases(name)) for name in FAMILIES}
    unique = {row.prompt for rows in partitions.values() for row in rows}
    if prompts & unique or len(unique) != sum(map(len, partitions.values())):
        raise ValueError('A prospective case overlaps an earlier evaluation or training case')
    runtime = UnifiedKuma.from_profile(profile, settings)
    write_report(output.with_name('cases.json'), {key: [asdict(row) for row in rows] for key, rows in partitions.items()})
    report = {'complete': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
              'scope': 'Verified fictional ET/PPU states' if technical else 'Verified fictional historical references',
              'selection_rule': 'Prefer the best positive gain on calibration. Check held gain and unchanged controls before promotion.',
              'calibration': {}, 'held': {}, 'controls': {}, 'selection': None}
    start, stop, column = add_candidate(runtime, 512)
    if [start, stop] != archived['band']:
        raise ValueError('GPU candidates use a different projection')
    weights = {}
    for method, arm in archived['arms'].items():
        path = source / f'{method}.pt'
        if file_hash(path) != arm['weights_sha256']:
            raise ValueError(f'Invalid GPU delta: {method}')
        weight = torch.load(path, map_location='cpu', weights_only=True)
        if weight.shape != column.shape or not torch.isfinite(weight).all():
            raise ValueError(f'Invalid GPU tensor: {method}')
        weights[method] = weight
    for split, rows in partitions.items():
        reference = runtime.write(rows, evaluate, NAMES)['answers']
        count = sum(row['answer'] is not None for row in reference.values())
        values = {'v3': count, 'cases': len(rows), 'arms': {}, 'baseline_answers': reference}
        for method, weight in weights.items():
            values['arms'][method] = score(runtime, rows, reference, column, weight)
        if not technical:
            pending = [normalize_historical_case(row) for row in rows if reference[row.key]['answer'] is None]
            outputs = runtime.evaluate_writer(pending, evaluate) if pending else {}
            values['normalized_without_training'] = count + sum(row['answer'] is not None for row in outputs.values())
        report[split] = values
        if split == 'calibration':
            ranked = sorted(weights, key=lambda m: (values['arms'][m]['correct'], m == 'reptile'), reverse=True)
            if values['arms'][ranked[0]]['correct'] > count:
                report['selection'] = ranked[0]
        write_report(output, report)
        print(split, count, {name: row['correct'] for name, row in values['arms'].items()},
              'normalization', values.get('normalized_without_training'), '/', len(rows), flush=True)
    reference = runtime.write(controls, evaluate, NAMES)['answers']
    for method, weight in weights.items():
        report['controls'][method] = score(runtime, controls, reference, column, weight)
    selected = report['selection']
    report['eligible_for_release_check'] = bool(
        selected and report['held']['arms'][selected]['correct'] > report['held']['v3']
        and not report['controls'][selected]['changes']
        and report['held']['arms'][selected]['correct'] > report['held'].get('normalized_without_training', report['held']['v3'])
    )
    report['complete'] = True
    write_report(output, report)
    print('decision', selected, report['eligible_for_release_check'], flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'fixtures', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--technical', action='store_true', help='Use held-out ET/PPU technical states')
    args = parser.parse_args()
    torch.set_num_threads(3)
    run(**vars(args))


if __name__ == '__main__':
    main()

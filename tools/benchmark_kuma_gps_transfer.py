"""Compare matched training on new, fictional GPS procedure families."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate
from tools.train_kuma_unified import cache, make_schedule, train
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import compare, read


FAMILIES = {
    'train': ('digitalização de discos de acetato', 'revisão de suportes de vitral',
              'tratamento de molduras de gravura', 'manutenção de maquetes topográficas',
              'inventário de negativos de vidro', 'higienização de cartazes históricos',
              'reparo de vitrines de mineralogia', 'catalogação de cilindros fonográficos'),
    'calibration': ('triagem de matrizes de xilogravura', 'montagem de gavetas de herbário'),
    'held': ('acondicionamento de fitas de telex', 'restauro de teares de demonstração',
             'conferência de cadernos de campo', 'recuperação de mapas em tecido'),
}
STATES = ('conflict', 'historic', 'incorporated', 'acceptance_pending')
LAYOUT = {
    'train': ('Ficha fictícia de {family}.\nLote de revisão {record}\n{fact}\nQual ação cabe a seguir?\nResposta:',
              'Cadastro técnico de {family}.\nRegistro {record} // {fact}\nRedija a orientação ao fiscal.\nResposta:'),
    'calibration': ('Caderno de conformidade — {family}\nApontamento {record}: {fact}\nRegistre a providência.\nResposta:',),
    'held': ('Termo de transição da equipe para {family}\n| ficha {record} | {fact} |\nQue retorno cabe no GPS?\nResposta:',
             'PARECER DE CONTINUIDADE\nDemanda: {family}\nOcorrência {record}\n{fact}\nO que segue à próxima etapa?\nResposta:'),
}
FACTS = {
    'train': ('Versão validada [A]; proposta recebida [B]; campo [F] em divergência.',
              'No acervo de contratos encerrados consta [H] para [F]; a demanda aberta requer confirmação.',
              'O componente [S] compõe a linha de medição [I] da ET como etapa auxiliar.',
              'A fiscalização ainda vai aprovar o documento de aceite do item [I].'),
    'calibration': ('O cadastro de [F] tem dois lançamentos: [A] vigente e [B] sugerido.',
                    'Apenas o processo arquivado atribui [H] a [F]; a revisão corrente está em branco.',
                    'Na planilha, [I] é a entrega principal; [S] faz parte do mesmo escopo.',
                    'A entrega [I] tem previsão de medição, mas o comprovante de aceite segue sem aprovação.'),
    'held': ('O campo [F] apresenta [A] na revisão aprovada e [B] no pedido de alteração ainda em análise.',
             'Anexo encerrado: [H] para [F]. O processo corrente segue sem valor validado.',
             'A nota de escopo inclui [S] na execução de [I], cuja unidade mede o conjunto entregue.',
             'Há registro da vistoria de [I], mas a ET ainda precisa definir a prova de aceite aplicável.'),
}


def fixtures(split):
    layouts = LAYOUT[split]
    for index, family in enumerate(FAMILIES[split], 1):
        for position, state in enumerate(STATES):
            group = NAMES.index(state)
            for repeat in range(4):
                record = f'{index:02d}.{repeat + 1:02d}'
                values = ({'F': 'o local de inspeção', 'A': 'Sala Norte', 'B': 'Pavilhão Azul'},
                          {'F': 'a identificação da ordem de serviço', 'H': f'OS arquivada 000{record}'},
                          {'I': record, 'S': f'a inspeção visual de {family}'},
                          {'I': record})[position]
                form = layouts[repeat % len(layouts)]
                prompt = form.format(family=family, record=record, fact=FACTS[split][position])
                yield Case(f'{split}-{state}-{record}', family, group, prompt,
                           WORDING[group][repeat % 2], values)


def add_candidate(runtime, width):
    model = runtime.model
    start = max(stop for band in model.bands.values() for _, stop in band.values())
    stop = start + width
    if stop > model.cfg.hidden:
        raise ValueError('Not enough unused feed-forward columns')
    index = len(model.blocks) - 1
    columns = model.blocks[index].down.weight[:, start:stop]
    if torch.count_nonzero(columns):
        raise ValueError('Candidate projection must be empty')
    model.bands['gps_transfer'] = {index: (start, stop)}
    return start, stop, columns


def score(runtime, rows, reference, columns, weights):
    pending = [row for row in rows if reference[row.key]['answer'] is None]
    with torch.no_grad():
        columns.copy_(weights)
    try:
        retries = runtime.evaluate_writer(pending, evaluate, band='gps_transfer') if pending else {}
    finally:
        with torch.no_grad():
            columns.zero_()
    answers = {**reference, **{key: value for key, value in retries.items() if value['answer'] is not None}}
    return compare(reference, answers, rows)


def run(checkpoint, source, output, *, device='cpu', rounds=2, baseline_only=False):
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / 'report.json'
    origin = read(source)
    partitions = {split: list(fixtures(split)) for split in FAMILIES}
    controls = [Case(**row) for row in origin['protected']]
    replay_by_prompt = {row['prompt']: Case(**row) for row in origin['training'][0]}
    replay = list(replay_by_prompt.values())
    groups = (*partitions.values(), controls, replay)
    if len({row.prompt for rows in groups for row in rows}) != sum(map(len, groups)):
        raise ValueError('Duplicate prompt in experiment partitions')
    write_report(output / 'cases.json', {name: [asdict(row) for row in rows]
                                         for name, rows in {**partitions, 'controls': controls, 'replay': replay}.items()})
    runtime = UnifiedKuma(checkpoint, device=device)
    report = {'checkpoint_sha256': file_hash(checkpoint), 'device': device, 'status': 'baseline',
              'scope': 'Constrained Portuguese drafting from verified fictional states, with references filled from evidence.',
              'families': FAMILIES, 'arms': {}, 'decisions': {}}
    evaluation = {split: partitions[split] for split in ('calibration', 'held')}
    evaluation['controls'] = controls
    reference = {}
    for split, rows in evaluation.items():
        answers = runtime.write(rows, evaluate, NAMES)['answers']
        reference.update(answers)
        report.setdefault('baseline', {})[split] = {
            'correct': sum(row['answer'] is not None for row in answers.values()),
            'cases': len(rows), 'answers': answers,
        }
        write_report(report_path, report)
        print(split, report['baseline'][split]['correct'], len(rows), flush=True)
    if baseline_only:
        return report

    report['status'] = 'training'
    start, stop, columns = add_candidate(runtime, 512)
    report['band'] = [start, stop]
    write_report(report_path, report)
    schedule = cache(runtime, make_schedule(partitions['train'], replay), start, stop)
    weights_by_method = {}
    for method in ('sequential', 'reptile'):
        weights, stats = train(runtime, schedule, stop - start, meta=method == 'reptile', rounds=rounds)
        weights_by_method[method] = weights
        file = output / f'{method}.pt'
        torch.save(weights.cpu(), file)
        validation = score(runtime, evaluation['calibration'], reference, columns, weights)
        report['arms'][method] = {**stats, 'weights_sha256': file_hash(file), 'calibration': validation}
        write_report(report_path, report)
        print(method, 'calibration', validation['correct'], validation['cases'], flush=True)
    ranked = sorted(report['arms'], key=lambda name: (report['arms'][name]['calibration']['correct'], name == 'reptile'),
                    reverse=True)
    chosen = ranked[0] if report['arms'][ranked[0]]['calibration']['correct'] > report['baseline']['calibration']['correct'] else None
    report['decisions']['calibration_selection'] = chosen
    for method, weights in weights_by_method.items():
        for split in ('held', 'controls'):
            result = score(runtime, evaluation[split], reference, columns, weights)
            report['arms'][method][split] = result
            print(method, split, result['correct'], result['cases'], flush=True)
    candidate = report['arms'].get(chosen)
    report['decisions']['eligible_for_release_check'] = bool(
        candidate and not candidate['controls']['changes']
        and candidate['held']['correct'] > report['baseline']['held']['correct']
    )
    report['status'] = 'complete'
    write_report(report_path, report)
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('checkpoint', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--device', default='cpu', choices=('cpu', 'cuda'))
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--baseline-only', action='store_true')
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('Choose at least one matched training round')
    torch.set_num_threads(2)
    run(**vars(args))


if __name__ == '__main__':
    main()

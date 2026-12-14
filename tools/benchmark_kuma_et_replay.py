"""Measure whether replay mitigates forgetting during ET passage adaptation."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_evidence_retrieval_meta import Ranker
from tools.benchmark_kuma_et_passage_meta import collection, encode, evaluate, fictional_et, scores
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import REPLICATION


CALIBRATION_SUPPORT = (
    ('1', 'O que ocorreu com os registros para que a estação decidisse preservá-los?'),
    ('3', 'Que edição da instrução MET-14 orienta o inventário dos boletins?'),
    ('6', 'Quantos lotes de inventário foram programados para a linha 4.01?'),
    ('11', 'Que registro comprova a apresentação das cópias da linha 4.2?'),
)
RETENTION_CONTROLS = (
    ('review', 'Qual foi a data do pagamento efetivo pelo serviço?'),
    ('review', 'Em que dia o fiscal assinou o aceite na prática?'),
    ('review', 'Qual norma substituiu a citada na ET no catálogo do emissor?'),
)
RATIOS = (0.0, 0.25, 0.5, 0.75)
RATE = .4

MAPS = (
    'As folhas do acervo cartográfico fictício estão frágeis e as consultas causam rasgos.',
    'Catalogar mapas antigos e gerar cópias de consulta. A restauração fica fora do escopo.',
    'Usar o procedimento fictício CT-46, revisão 5, indicado pela curadoria.',
    'Folha de articulação é o mapa que identifica os limites das folhas vizinhas.',
    'Local de execução: Sala Safira, no Arquivo Cartográfico do Bosque.',
    'Item 8.1: Serviço: organização de mapas; Unidade: lote; Quantidade: 9\n'
    'Item 8.2: Serviço: digitalização; Unidade: arquivo; Quantidade: 18',
    'Cada cópia deve ter resolução de 600 dpi e metadados de escala.',
    'Designar um cartógrafo e um técnico de digitalização documental.',
    'Prazo de execução: 33 dias corridos contados da liberação das folhas.',
    'A indexação pode ser terceirizada mediante autorização prévia por escrito.',
    'Medição do item 8.2: Unidade: arquivo; Evento: entrega das cópias; Evidência: registro de arquivos; Aceite: inspeção da escala',
    'A contratada deve proteger as folhas com embalagens neutras durante todo o manuseio.',
    'A Petrobras deve habilitar o acesso à sala e fornecer a relação das folhas.',
)
MAP_SUPPORT = (
    ('1', 'Que risco levou a curadoria a iniciar o trabalho de catalogação?'),
    ('3', 'Qual edição do procedimento CT-46 se aplica a este trabalho?'),
    ('6', 'Que volume de organização de mapas foi previsto para a linha 8.1?'),
    ('11', 'Qual comprovante deve acompanhar as cópias da linha 8.2?'),
)
MAP_QUERIES = (
    ('1', 'Que problema das folhas antigas se pretende resolver com o serviço?'),
    ('2', 'A restauração física das folhas está entre as entregas contratadas?'),
    ('3', 'Que instrução da curadoria serve de base e em qual edição?'),
    ('4', 'O que significa folha de articulação nesta especificação técnica?'),
    ('5', 'Em qual sala devemos trabalhar com os mapas?'),
    ('6', 'Quais trabalhos estão listados para as linhas 8.1 e 8.2?'),
    ('7', 'Quais condições de resolução e metadados valem para cada cópia?'),
    ('8', 'Que perfis devem trabalhar na equipe de digitalização?'),
    ('9', 'Quanto tempo teremos depois que as folhas forem liberadas?'),
    ('10', 'É possível repassar a indexação a uma empresa externa?'),
    ('11', 'Que registro a fiscalização deve conferir para medir a linha 8.2?'),
    ('12', 'Que cuidado com as embalagens cabe à prestadora?'),
    ('13', 'O que o contratante precisa disponibilizar antes do manuseio?'),
    ('review', 'O arquivo de mapas já recebeu o pagamento da última parcela?'),
    ('review', 'Quem aceitou na prática os arquivos digitalizados?'),
    ('review', 'Qual preço unitário consta para a digitalização dos mapas?'),
    ('review', 'Qual a revisão vigente do CT-46 no portal da instituição?'),
    ('review', 'Onde posso protocolar a impugnação desta contratação?'),
    ('review', 'Informe meu saldo pessoal e meus reembolsos em aberto.'),
)


def retention_questions(family):
    quantity, measure = ('1.1', '1.2') if family == 'botanica' else ('3.01', '3.02')
    rows = {section: phrases[0] for section, phrases in REPLICATION.items()}
    rows['6'] = f'O que está previsto na linha {quantity} da ET para o acervo?'
    rows['11'] = f'Qual comprovante a ET pede para aferir a entrega da linha {measure}?'
    return [*rows.items(), *RETENTION_CONTROLS]


def adapt(head, support, replay, ratio):
    candidate = deepcopy(head)

    def loss(batch):
        vectors, sources, expected = batch
        return F.cross_entropy(candidate(vectors, sources), expected)

    mixed = (1 - ratio) * loss(support)
    if ratio:
        mixed += ratio * torch.stack([loss(batch) for batch in replay]).mean()
    parameters = tuple(candidate.parameters())
    gradients = torch.autograd.grad(mixed, parameters)
    with torch.no_grad():
        for weight, gradient in zip(parameters, gradients, strict=True):
            weight.sub_(gradient, alpha=RATE)
    return candidate


def summary(rows):
    return {key: rows[key] for key in ('section_hits', 'safe_reviews', 'wrong_citations')}


def metrics_per_case(rows):
    return {row['question']: (row['expected'], row['selected']) for row in rows}


def retention_passed(before, after):
    for family, old in before.items():
        observed = metrics_per_case(after[family]['rows'])
        if any(row['expected'] == row['selected'] and observed[row['question']] != (row['expected'], row['selected'])
               for row in old['rows']):
            return False
        if after[family]['wrong_citations'] > old['wrong_citations']:
            return False
    return True


def run(profile, botanical_report, previous, output, *, recalibrate=False):
    settings, prior = read(profile), read(previous)
    if not prior['complete'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected a complete passage experiment from the active checkpoint')
    items = collection(read(botanical_report)['fixture'])
    items['retention'] = {f'{family}-retencao': (document, [retention_questions(family)])
                          for family, (document, _) in items['training'].items()}
    items['calibration']['estacao'][1].append(CALIBRATION_SUPPORT)
    if recalibrate:
        items['replication'] = {'mapas': (fictional_et('mapas', MAPS), [MAP_QUERIES, MAP_SUPPORT])}
        other_questions = {q for split, families in items.items() if split != 'replication'
                           for _, batches in families.values() for batch in batches for _, q in batch}
        map_questions = {q for _, q in (*MAP_QUERIES, *MAP_SUPPORT)}
        if map_questions & other_questions or len(map_questions) != len(MAP_QUERIES) + len(MAP_SUPPORT):
            raise ValueError('Replication queries overlap with the experiment')
    known_questions = {q for split, families in items.items() if split != 'retention'
                       for _, batches in families.values() for batch in batches for _, q in batch}
    if any(q in known_questions for _, batches in items['retention'].values() for batch in batches for _, q in batch):
        raise ValueError('Retention checks overlap with training or adaptation')
    runtime = UnifiedKuma.from_profile(profile, settings)
    datasets, citations = encode(items, runtime)
    replay = [batch for _, batches in datasets['training'].values() for batch in batches]
    calibration_labels, (calibration_batch, calibration_support) = datasets['calibration']['estacao']
    calibration_questions, _ = items['calibration']['estacao'][1]
    held_labels, (held_batch, held_support) = datasets['held']['matrizes']
    held_questions, _ = items['held']['matrizes'][1]
    output.mkdir(parents=True, exist_ok=False)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'prior_report_sha256': file_hash(previous),
              'support_cases': 4, 'replay_cases': sum(len(batch[2]) for batch in replay), 'learning_rate': RATE,
              'recalibration': recalibrate,
              'selection': 'Use calibration only. Require zero wrong citations and no loss on known documents.',
              'candidate_promoted': False, 'arms': {}}
    print('Encoded ETs and independent retention questions', flush=True)
    for rule in ('sequential', 'reptile'):
        key = f'shared_{rule}'
        weight_path = previous.with_name(f'{key}.pt')
        if file_hash(weight_path) != prior['arms'][key]['weights_sha256']:
            raise ValueError(f'Checkpoint mismatch for {key}')
        checkpoint = torch.load(weight_path, weights_only=True, map_location='cpu')
        head = Ranker(checkpoint['width'], 24, checkpoint['separate_sources'])
        head.load_state_dict(checkpoint['state'], strict=True)
        threshold = checkpoint['threshold']

        def on_calibration(candidate, margin=threshold):
            return evaluate(candidate, calibration_batch, calibration_labels, calibration_questions,
                            citations['estacao'], margin)

        def on_held(candidate, margin=threshold):
            return evaluate(candidate, held_batch, held_labels, held_questions, citations['matrizes'], margin)

        def on_known(candidate, margin=threshold):
            return {family: evaluate(candidate, batch, labels, items['retention'][family][1][0],
                                     citations[family], margin)
                    for family, (labels, (batch,)) in datasets['retention'].items()}

        before = on_known(head)
        calibration = on_calibration(head)
        candidates = []
        for ratio in RATIOS:
            adapted = adapt(head, calibration_support, replay, ratio)
            margins = [threshold]
            if recalibrate:
                _, observed = scores(adapted, calibration_batch)
                margins = sorted({threshold, *observed})
            for margin in margins:
                measured = on_calibration(adapted, margin)
                known = on_known(adapted, margin)
                retention = retention_passed(before, known)
                candidates.append({'ratio': ratio, 'threshold': margin, 'calibration': summary(measured),
                                   'retention_passed': retention,
                                   'retention': {family: summary(rows) for family, rows in known.items()}})
        possible = [row for row in candidates if row['retention_passed'] and not row['calibration']['wrong_citations']
                    and row['calibration']['section_hits'] > calibration['section_hits']]
        selected = max(possible, key=lambda row: (row['calibration']['section_hits'], -row['ratio'], row['threshold']),
                       default=None)
        chosen = selected['ratio'] if selected else None
        baseline = on_held(head)
        no_replay = on_held(adapt(head, held_support, replay, 0))
        if (metrics_per_case(baseline['rows']) != metrics_per_case(prior['arms'][key]['held']['rows'])
                or metrics_per_case(no_replay['rows']) != metrics_per_case(prior['arms'][key]['after_four_examples']['rows'])):
            raise ValueError(f'Previous result did not replicate for {rule}')
        held = []
        for ratio in RATIOS:
            adapted = adapt(head, held_support, replay, ratio)
            margin = selected['threshold'] if ratio == chosen else threshold
            measured, known = on_held(adapted, margin), on_known(adapted, margin)
            path = output / f'{rule}-replay-{int(ratio * 100)}.pt'
            torch.save({**checkpoint, 'state': adapted.state_dict(), 'replay_ratio': ratio, 'threshold': margin}, path)
            held.append({'ratio': ratio, 'selected_on_calibration': ratio == chosen, 'held': measured,
                         'retention': known, 'retention_passed': retention_passed(before, known),
                         'weights': path.name, 'weights_sha256': file_hash(path)})
        report['arms'][rule] = {'baseline': baseline, 'baseline_retention': before, 'baseline_calibration': summary(calibration),
                                'calibration': candidates, 'selected_ratio': chosen, 'selected_config': selected,
                                'held': held}
        if recalibrate:
            labels, (map_batch, map_support) = datasets['replication']['mapas']
            map_baseline = evaluate(head, map_batch, labels, MAP_QUERIES, citations['mapas'], threshold)
            # The fixed 75% comparison repeats the preceding trial's documented ratio on a fresh ET.
            map_replay = adapt(head, map_support, replay, .75)
            arms = {'baseline': map_baseline,
                    'fixed_replay': evaluate(map_replay, map_batch, labels, MAP_QUERIES, citations['mapas'], threshold),
                    'fixed_replay_retention_passed': retention_passed(before, on_known(map_replay))}
            if selected:
                map_adapted = adapt(head, map_support, replay, chosen)
                margin = selected['threshold']
                arms.update(selected=evaluate(map_adapted, map_batch, labels, MAP_QUERIES, citations['mapas'], margin),
                            selected_retention_passed=retention_passed(before, on_known(map_adapted, margin)))
            report['arms'][rule]['replication'] = arms
            print(rule, 'new ET', summary(arms['baseline']), summary(arms['fixed_replay']), flush=True)
        print(rule, 'selected', chosen, [(row['ratio'], summary(row['held']), row['retention_passed']) for row in held], flush=True)
    write_report(output / 'report.json', {**report, 'complete': True})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'botanical_report', 'previous', 'output'):
        parser.add_argument(argument, type=Path)
    parser.add_argument('--recalibrate', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))

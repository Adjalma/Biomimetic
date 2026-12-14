"""Compare individual classifiers, seed consensus and a single averaged head."""

from argparse import ArgumentParser
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import encode, measure, probabilities
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FRESH_SERVICES = (
    ('Lavagem a seco de cortinas sem alvejante',
     ('Limpeza a seco das cortinas sem uso de alvejante', 'Lavar a seco as cortinas, sem aplicar alvejante'),
     ('Lavagem úmida de cortinas sem alvejante', 'Lavagem a seco de cortinas com alvejante',
      'Lavagem a seco de estofados sem alvejante')),
    ('Indexação de imagens por número de série',
     ('Indexar as imagens pelo número de série', 'Criar o índice das imagens segundo o número de série'),
     ('Indexação de imagens por assunto', 'Indexação de imagens pela data de recebimento',
      'Renomeação de imagens por número de série')),
    ('Fornecimento de laudos em DOCX com campos editáveis',
     ('Entregar os laudos em DOCX com campos que possam ser editados', 'Disponibilização de laudos editáveis em DOCX'),
     ('Fornecimento de laudos em PDF/A com campos editáveis', 'Fornecimento de laudos em DOCX com campos bloqueados',
      'Fornecimento de minutas em DOCX com campos editáveis')),
    ('Medição de umidade de painéis a cada 15 dias',
     ('Medir a umidade dos painéis de 15 em 15 dias', 'Aferição da umidade dos painéis a cada 15 dias'),
     ('Medição de umidade de painéis a cada 30 dias', 'Medição da temperatura de painéis a cada 15 dias',
      'Medição de umidade do piso a cada 15 dias')),
    ('Conferência externa de medidores sem abertura do lacre',
     ('Conferir os medidores pelo lado externo, mantendo o lacre fechado',
      'Verificação externa dos medidores sem romper o lacre'),
     ('Conferência externa de medidores com abertura do lacre', 'Calibração de medidores sem abertura do lacre',
      'Conferência externa de válvulas sem abertura do lacre')),
)

INDEPENDENT_SERVICES = (
    ('Conservação de manuscritos em envelopes de papel neutro',
     ('Preservar os manuscritos em envelopes de papel neutro', 'Guardar os manuscritos para conservação em envelopes de papel neutro'),
     ('Conservação de manuscritos em envelopes plásticos', 'Restauração de manuscritos em envelopes de papel neutro',
      'Conservação de mapas em envelopes de papel neutro')),
    ('Produção de inventário em CSV com delimitador vírgula',
     ('Criar inventário no formato CSV com campos separados por vírgula', 'Gerar inventário CSV usando a vírgula como delimitador'),
     ('Produção de inventário em XLSX com delimitador vírgula', 'Produção de inventário em CSV com delimitador ponto e vírgula',
      'Validação do inventário existente em CSV com delimitador vírgula')),
    ('Recolhimento de amostras a cada 20 minutos',
     ('Recolher as amostras de 20 em 20 minutos', 'Coleta das amostras em intervalos de 20 minutos'),
     ('Recolhimento de amostras a cada 30 minutos', 'Certificação de amostras a cada 20 minutos',
      'Recolhimento de resíduos a cada 20 minutos')),
    ('Leitura de etiquetas sem remoção da película',
     ('Ler as etiquetas sem retirar a película', 'Fazer a leitura das etiquetas mantendo a película no lugar'),
     ('Leitura de etiquetas com remoção da película', 'Troca de etiquetas sem remoção da película',
      'Leitura de códigos nas embalagens sem remoção da película')),
    ('Classificação de fotografias por data de recebimento',
     ('Classificar as fotografias pela data de recebimento', 'Ordenar as fotografias segundo a data em que foram recebidas'),
     ('Classificação de fotografias por data de emissão', 'Classificação de fotografias por assunto',
      'Digitalização de fotografias por data de recebimento')),
    ('Conferência do comprimento de cabos com régua calibrada',
     ('Conferir o comprimento dos cabos usando régua calibrada', 'Verificar o comprimento dos cabos por meio de régua calibrada'),
     ('Conferência do comprimento de cabos com trena sem calibração', 'Conferência do comprimento de tubos com régua calibrada',
      'Conferência do diâmetro de cabos com régua calibrada')),
)


def summarize(rows, decisions):
    return {'equivalents': sum(label for _, _, label in rows), 'changes': sum(not label for _, _, label in rows),
            'accepted': sum(label and decision for (_, _, label), decision in zip(rows, decisions, strict=True)),
            'wrong': sum(not label and decision for (_, _, label), decision in zip(rows, decisions, strict=True))}


def run(profile, study, output, *, fresh_from=None, independent=False):
    settings, evidence = read(profile), read(study)
    if not evidence['complete'] or evidence['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('An intact comparison of seeds is required')
    runs = {}
    for seed, run in evidence['runs'].items():
        path = Path(run['report'])
        if file_hash(path) != run['sha256']:
            raise ValueError(f'Seed report changed: {seed}')
        runs[seed] = path, read(path)
    partitions = next(iter(runs.values()))[1]['partitions']
    if any(item['partitions'] != partitions for _, item in runs.values()):
        raise ValueError('Seed reports use different examples')
    groups = {'calibration': partitions['calibration'],
              'previous': [row for family in partitions['earlier'] for row in family],
              'reserved': [row for family in partitions['reserved'] for row in family]}
    preserved = read(fresh_from) if fresh_from is not None else None
    if independent and preserved is None:
        raise ValueError('The independent test requires a frozen ensemble')
    fresh_services = INDEPENDENT_SERVICES if independent else FRESH_SERVICES
    if preserved is not None:
        if (not preserved['complete'] or preserved['checkpoint_sha256'] != settings['checkpoint_sha256']
                or preserved['source_sha256'] != file_hash(study)):
            raise ValueError('The saved ensemble is incompatible')
        archived_rows = [*partitions['calibration'], *(row for name, groups_ in partitions.items()
                         if name != 'calibration' for family in groups_ for row in family)]
        known = {left.casefold() for left, _, _ in archived_rows}
        if independent:
            known.update(left.casefold() for left, _, _ in FRESH_SERVICES)
        if any(left.casefold() in known for left, _, _ in fresh_services):
            raise ValueError('Fresh families overlap with the original experiment')
        groups = {'fresh': [(left, right, label) for left, equivalent, changes in fresh_services
                            for label, descriptions in ((True, equivalent), (False, changes)) for right in descriptions]}
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    texts = {text for rows in groups.values() for left, right, _ in rows for text in (left, right)}
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}
    output.mkdir(parents=True, exist_ok=False)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(study),
              'complete': False, 'promoted': False, 'seeds': list(runs), 'arms': {}}
    if preserved is not None:
        report['frozen_ensemble_sha256'] = file_hash(fresh_from)
        report['fresh_families'] = len(fresh_services)
        report['independent'] = independent
    for name in sorted(next(iter(runs.values()))[1]['arms']):
        heads, thresholds = {}, {}
        for seed, (path, details) in runs.items():
            weights = path.with_name(name + '.pt')
            if file_hash(weights) != details['arms'][name]['weights_sha256']:
                raise ValueError(f'Classifier changed: {name} {seed}')
            record = torch.load(weights, map_location='cpu', weights_only=True)
            head = nn.Linear(record['state']['weight'].shape[1], 1)
            head.load_state_dict(record['state'], strict=True)
            heads[seed] = head
            thresholds[seed] = record['threshold']
        ordering = name.startswith('ordering_')
        encoded = {group: encode(rows, vectors, True, requirements=ordering) for group, rows in groups.items()}
        average = nn.Linear(next(iter(heads.values())).in_features, 1)
        if preserved is None:
            calibration = {seed: measure(head, groups['calibration'], encoded['calibration'], thresholds[seed])
                           for seed, head in heads.items()}
            seed = max(calibration, key=lambda key: (calibration[key]['accepted_equivalents'], -int(key)))
            with torch.no_grad():
                for key, parameter in average.named_parameters():
                    parameter.copy_(torch.stack([dict(head.named_parameters())[key] for head in heads.values()]).mean(0))
            threshold = max(score for (_, _, label), score in zip(groups['calibration'], probabilities(average, encoded['calibration']),
                                                                  strict=True) if not label)
            weights = output / (name + '.pt')
            torch.save({'state': average.state_dict(), 'threshold': threshold, 'ordering_feature': ordering,
                        'checkpoint_sha256': settings['checkpoint_sha256']}, weights)
        else:
            saved = preserved['arms'][name]
            seed = saved['selected_seed']
            weights = fresh_from.with_name(name + '.pt')
            if file_hash(weights) != saved['averaged_weights_sha256']:
                raise ValueError(f'Ensemble weights changed: {name}')
            model = torch.load(weights, map_location='cpu', weights_only=True)
            average.load_state_dict(model['state'], strict=True)
            threshold = model['threshold']
        outcomes = {}
        for group, rows in groups.items():
            scores = {key: probabilities(head, encoded[group]) for key, head in heads.items()}
            votes = [sum(scores[key][i] > thresholds[key] for key in heads) for i in range(len(rows))]
            decisions = {'individual': [score > thresholds[seed] for score in scores[seed]],
                         'majority': [vote >= 2 for vote in votes], 'unanimous': [vote == len(heads) for vote in votes],
                         'averaged_weights': [score > threshold for score in probabilities(average, encoded[group])]}
            outcomes[group] = {method: summarize(rows, picked) for method, picked in decisions.items()}
            outcomes[group]['rows'] = [{'et': left, 'ppu': right, 'equivalent': label, 'votes': votes[i],
                                        'accepted': {method: picked[i] for method, picked in decisions.items()}}
                                       for i, (left, right, label) in enumerate(rows)]
        report['arms'][name] = {'selected_seed': seed, 'average_threshold': threshold,
                                'averaged_weights_sha256': file_hash(weights), 'groups': outcomes}
        print(name, {k: {n: (m['accepted'], m['wrong']) for n, m in v.items() if n != 'rows'}
                     for k, v in outcomes.items() if k != 'calibration'}, flush=True)
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'study', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--fresh-from', type=Path)
    parser.add_argument('--independent', action='store_true')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))

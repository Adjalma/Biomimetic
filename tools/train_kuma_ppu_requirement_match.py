"""Train and compare description heads on narrow changes in technical requirements."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import (CALIBRATION, HELD, TRAIN, TRAIN_REQUIREMENTS, encode, labels,
                                                       measure, probabilities, train, update)
from tools.benchmark_kuma_ppu_description_replay import REPLICATION
from tools.benchmark_kuma_ppu_seed_ensemble import FRESH_SERVICES, INDEPENDENT_SERVICES
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RESERVED = (
    ('Catalogação de placas em ordem alfabética',
     ('Catalogar as placas por ordem alfabética', 'Registrar as placas em sequência alfabética'),
     ('Catalogação de placas por código', 'Catalogação de placas por número de série')),
    ('Entrega de fichas em PDF/A com campos pesquisáveis',
     ('Entregar as fichas em PDF/A com pesquisa por campos', 'Fornecer fichas em PDF/A com campos pesquisáveis'),
     ('Entrega de fichas em PDF com campos pesquisáveis', 'Entrega de fichas em PDF/A sem campos pesquisáveis')),
    ('Digitalização de negativos em 1200 dpi sem recorte',
     ('Digitalizar os negativos em 1200 dpi mantendo toda a imagem', 'Digitalização integral dos negativos a 1200 dpi'),
     ('Digitalização de negativos em 600 dpi sem recorte', 'Digitalização de negativos em 1200 dpi com recorte')),
)
SUPPORT = (
    ('Organizar o catálogo das placas alfabeticamente', 'Catalogação de placas por assunto'),
    ('Disponibilizar fichas em PDF/A com campos de busca', 'Produzir fichas em XLSX com campos pesquisáveis'),
    ('Converter os negativos inteiros a 1200 dpi', 'Digitalização de negativos em 900 dpi sem recorte'),
)
TRANSFER = (
    ('Acondicionamento de lâminas em caixas opacas',
     ('Guardar as lâminas em caixas que não deixam passar luz', 'Acondicionar lâminas em caixas opacas'),
     ('Acondicionamento de lâminas em caixas transparentes', 'Transporte de lâminas em caixas opacas')),
    ('Verificação dimensional de moldes sem contato',
     ('Verificar as dimensões dos moldes sem tocá-los', 'Conferência dimensional dos moldes sem contato'),
     ('Verificação dimensional de moldes com contato', 'Verificação da massa dos moldes sem contato')),
    ('Exportação de registros em CSV com delimitador ponto e vírgula',
     ('Exportar os registros para CSV usando ponto e vírgula como delimitador', 'Gerar CSV dos registros com separador ponto e vírgula'),
     ('Exportação de registros em CSV com delimitador vírgula', 'Exportação de registros em XLSX com delimitador ponto e vírgula')),
    ('Leitura do hidrômetro a cada 10 minutos',
     ('Ler o hidrômetro de 10 em 10 minutos', 'Registrar leituras do hidrômetro em intervalos de 10 minutos'),
     ('Leitura do hidrômetro a cada 20 minutos', 'Troca do hidrômetro a cada 10 minutos')),
)
NEW_HOLDOUT = (
    ('Montagem de suportes em alumínio sem soldagem',
     ('Montar os suportes de alumínio sem usar solda', 'Instalar os suportes de alumínio sem soldagem'),
     ('Montagem de suportes em alumínio com soldagem', 'Montagem de suportes em aço sem soldagem')),
    ('Conversão de plantas em SVG com camadas editáveis',
     ('Converter as plantas para SVG com camadas que possam ser editadas', 'Gerar arquivos SVG das plantas com camadas editáveis'),
     ('Conversão de plantas em PDF com camadas editáveis', 'Conversão de plantas em SVG com camadas bloqueadas')),
    ('Conferência das estações a cada 45 minutos',
     ('Conferir as estações a cada 45 minutos', 'Verificação das estações em intervalos de 45 minutos'),
     ('Conferência das estações a cada 15 minutos', 'Limpeza das estações a cada 45 minutos')),
    ('Triagem de gravações pela data de recebimento',
     ('Separar as gravações de acordo com a data em que foram recebidas', 'Triar as gravações por data de recebimento'),
     ('Triagem de gravações pela data de emissão', 'Triagem de gravações por assunto')),
)
NEW_SUPPORT = (
    ('Executar a montagem de suportes de alumínio sem soldagem', 'Soldar os suportes de alumínio'),
    ('Entregar plantas convertidas para SVG com edição das camadas', 'Converter plantas para DOCX com camadas editáveis'),
    ('Checar cada estação de 45 em 45 minutos', 'Conferência das estações a cada 30 minutos'),
    ('Fazer a triagem das gravações conforme a data de recebimento', 'Triagem de gravações por ordem alfabética'),
)


def counts(rows):
    return {key: sum(row[key] for row in rows)
            for key in ('equivalents', 'accepted_equivalents', 'scope_changes', 'false_equivalences')}


def run(profile, output, *, seed=821, expanded=False, matched_control=False):
    settings = read(profile)
    training = labels((*TRAIN, *TRAIN_REQUIREMENTS))
    calibration = [row for family in labels(CALIBRATION) for row in family]
    earlier = labels((*HELD, *(family[:3] for family in REPLICATION)))
    held = labels(RESERVED)
    examples = [[(family[0], positive, True), (family[0], negative, False)]
                for family, (positive, negative) in zip(RESERVED, SUPPORT, strict=True)]
    if expanded:
        if not matched_control:
            training += labels(TRANSFER)
        earlier += labels((*RESERVED, *FRESH_SERVICES, *INDEPENDENT_SERVICES))
        held = labels(NEW_HOLDOUT)
        examples = [[(family[0], positive, True), (family[0], negative, False)]
                    for family, (positive, negative) in zip(NEW_HOLDOUT, NEW_SUPPORT, strict=True)]
    all_rows = [*training, calibration, *earlier, *held, *examples]
    distinct = {(left, right) for group in all_rows for left, right, _ in group}
    if len(distinct) != sum(map(len, all_rows)):
        raise ValueError('Evaluation pairs overlap')
    encoder = UnifiedKuma.from_profile(profile, settings).view('encoder')
    texts = {text for group in all_rows for left, right, _ in group for text in (left, right)}
    with encoder.lock, encoder.model.active(encoder.role):
        vectors = {text: question_vector(encoder.model, text) for text in sorted(texts)}
    output.mkdir(parents=True, exist_ok=False)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'complete': False, 'promoted': False,
              'updates_per_arm': 320, 'seed': seed, 'expanded': expanded, 'matched_control': matched_control,
              'training_cases': sum(map(len, training)), 'arms': {},
              'partitions': {'training': training, 'calibration': calibration, 'earlier': earlier,
                             'reserved': held, 'support': examples}}
    for requirements in (False, True):
        def encode_rows(rows):
            return encode(rows, vectors, True, requirements=requirements)

        cal_batch = encode_rows(calibration)
        old = [encode_rows(rows) for rows in earlier]
        for rule, model in train([encode_rows(rows) for rows in training], rounds=80, seed=seed).items():
            name = f'{"ordering" if requirements else "baseline"}_{rule}'
            threshold = max(score for (_, _, positive), score in zip(calibration, probabilities(model, cal_batch), strict=True)
                            if not positive)
            baseline_old = [measure(model, rows, batch, threshold) for rows, batch in zip(earlier, old, strict=True)]
            evidence = []
            for rows, support in zip(held, examples, strict=True):
                batch = encode_rows(rows)
                adapted = deepcopy(model)
                update(adapted, encode_rows(support), .2)
                evidence.append({'before': measure(model, rows, batch, threshold),
                                 'after': measure(adapted, rows, batch, threshold),
                                 'retention': [measure(adapted, known, features, threshold)
                                               for known, features in zip(earlier, old, strict=True)]})
            weights = output / f'{name}.pt'
            torch.save({'state': model.state_dict(), 'ordering_feature': requirements, 'threshold': threshold,
                        'checkpoint_sha256': settings['checkpoint_sha256']}, weights)
            totals = {phase: counts([row[phase] for row in evidence]) for phase in ('before', 'after')}
            retention = [counts(row['retention']) for row in evidence]
            report['arms'][name] = {'weights_sha256': file_hash(weights), 'threshold': threshold, 'reserved': totals,
                                    'earlier_before': counts(baseline_old), 'earlier_after': retention,
                                    'earlier_cases': baseline_old, 'cases': evidence}
            print(name, totals, 'previous', [(row['accepted_equivalents'], row['false_equivalences']) for row in retention], flush=True)
    report['complete'] = True
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--seed', type=int, default=821)
    parser.add_argument('--expanded', action='store_true')
    parser.add_argument('--matched-control', action='store_true', help='Use the original curriculum on the expanded holdout')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))
